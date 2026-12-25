import json
import sqlite3
import time
from collections.abc import Iterable
from datetime import date

from workbench import initiative_slots, milestone_summary, preflight, work_categories
from workbench.dispatch_hold import is_holding, lifts_hold
from workbench.errors import (
    page_numbers,
    require,
    require_choice,
    require_current_version,
    require_optional_choice,
    string,
)
from workbench.paused import hides_paused
from workbench.statuses import STATES, TERMINAL

MILESTONES_SCHEMA_VERSION = 4

MILESTONE_STATES=('planned','active','done','cancelled')
MILESTONE_SCOPES=('project','workspace')
INITIATIVE_PREFIX='I'

NON_GATED_PARENT_TYPES=('proposal','research')
IMPLEMENTATION_TYPES=('planned','experimental')
LISTED_ID_LIMIT=5

def listed_ids(ids: Iterable[str]) -> str:
    ids=list(ids)
    shown=', '.join(ids[:LISTED_ID_LIMIT])
    return shown+(f' and {len(ids)-LISTED_ID_LIMIT} more' if len(ids)>LISTED_ID_LIMIT else '')

def gating(work_type: str | None, descendants: list[dict]) -> list[dict]:
    open_children = [child for child in descendants if child['status'] not in TERMINAL]
    if work_type in NON_GATED_PARENT_TYPES:
        return [child for child in open_children if child['work_type'] not in IMPLEMENTATION_TYPES]
    return open_children

def progress(rows: list) -> dict:
    counts={state:sum(r['status']==state for r in rows) for state in STATES}
    actionable=len(rows)-counts['cancelled']
    return {
        'total_tickets': len(rows),
        'work_items': len(rows),
        'done': counts['done'],
        'cancelled': counts['cancelled'],
        'remaining': actionable - counts['done'],
        'percent': round(100 * counts['done'] / actionable) if actionable else 0,
        'by_status': counts,
    }


def milestone_target_date(values: dict) -> str | None:
    target=values['target_date'] or None
    if target:
        require(isinstance(target,str),'target_date must be YYYY-MM-DD or null')
        try:
            require(date.fromisoformat(target).isoformat()==target,'target_date must be YYYY-MM-DD')
        except ValueError:
            require(False,'target_date must be YYYY-MM-DD')
    return target


def milestone_values(old: dict | None, data: dict, human: bool) -> tuple[dict, object, bool]:
    defaults = dict(
        title='', description='', outcome='', status='planned', target_date=None, dispatch_hold=False,
        major_initiative=False,
    )
    values = {**defaults, **(old or {}), **data}
    swap_with = values.pop('swap_with', None)
    require(type(values['dispatch_hold']) is bool, 'dispatch_hold must be true or false')
    require(
        human or not lifts_hold(old, values),
        'Only Kevin can lift an initiative dispatch hold (activate it or clear dispatch_hold)',
        403,
    )
    initiative_slots.check_designation(old, values, human)
    activating = initiative_slots.takes_slot(values) and not initiative_slots.takes_slot(old or {})
    require(
        activating or swap_with is None,
        'swap_with only applies when this change activates a major factory initiative',
    )
    require_choice(values['status'], MILESTONE_STATES, 'milestone status')
    require(
        values['target_date'] is None or isinstance(values['target_date'], str),
        'target_date must be YYYY-MM-DD or null',
    )
    return values, swap_with, activating


def next_milestone_key(db: sqlite3.Connection, project: str | None) -> tuple[str, int]:
    number = db.execute(
        'SELECT coalesce(max(number),0)+1 FROM milestones WHERE project_id IS ?', (project,)
    ).fetchone()[0]
    return f'{(project or INITIATIVE_PREFIX).upper()}-M{number}', number


UPDATED_MILESTONE_FIELDS = (
    'title', 'description', 'outcome', 'status', 'target_date', 'dispatch_hold', 'major_initiative', 'updated_at'
)


def write_milestone(db: sqlite3.Connection, key: str, old: dict | None, row: dict) -> None:
    if old:
        assignments = ','.join(f'{field}=?' for field in UPDATED_MILESTONE_FIELDS)
        db.execute(
            f'UPDATE milestones SET {assignments},version=version+1 WHERE id=?',
            (*(row[field] for field in UPDATED_MILESTONE_FIELDS), key),
        )
        return
    inserted = {'id': key, **row, 'version': 1}
    db.execute(
        f"INSERT INTO milestones({','.join(inserted)}) VALUES({','.join('?' * len(inserted))})",
        tuple(inserted.values()),
    )


class Planning:
    def validate_work_graph(self, db: sqlite3.Connection) -> None:
        edges={r[0]:set() for r in db.execute('SELECT id FROM tasks')}
        for row in db.execute('SELECT task_id,depends_on FROM dependencies'):
            edges[row[0]].add(row[1])
        for row in db.execute('SELECT id,parent_id FROM tasks WHERE parent_id IS NOT NULL'):
            edges[row[1]].add(row[0])
        incoming={key:0 for key in edges}
        for targets in edges.values():
            for target in targets:
                incoming[target]+=1
        ready=[key for key,count in incoming.items() if not count]
        visited=0
        while ready:
            key=ready.pop()
            visited+=1
            for target in edges[key]:
                incoming[target]-=1
                if not incoming[target]:
                    ready.append(target)
        require(visited==len(edges),'Dependencies and parent relationships would create a completion cycle',409)

    def descendants(self, db: sqlite3.Connection, key: str) -> list[dict]:
        if self.schema_version<MILESTONES_SCHEMA_VERSION:
            return []
        return [
            dict(r)
            for r in db.execute(
                '''WITH RECURSIVE tree(id) AS (
            SELECT id FROM tasks WHERE parent_id=? UNION ALL SELECT t.id FROM tasks t JOIN tree ON t.parent_id=tree.id)
            SELECT t.id,t.parent_id,t.milestone_id,t.title,t.status,t.project_id,t.work_type,t.number FROM tasks t \
JOIN tree ON tree.id=t.id''',
                (key,),
            )
        ]

    def gating_children(self, db: sqlite3.Connection, task: dict) -> list[dict]:
        return gating(task.get('work_type'), self.descendants(db, task['id']))

    def subtrees(self, db: sqlite3.Connection, ids: list[str]) -> dict[str, list[dict]]:
        found: dict[str, list[dict]] = {key: [] for key in ids}
        if self.schema_version < MILESTONES_SCHEMA_VERSION:
            return found
        for r in db.execute(
            '''WITH RECURSIVE tree(root,id) AS (
            SELECT parent_id,id FROM tasks WHERE parent_id IN (SELECT value FROM json_each(?)) UNION ALL
            SELECT tree.root,t.id FROM tasks t JOIN tree ON t.parent_id=tree.id)
            SELECT tree.root,t.id,t.parent_id,t.status,t.work_type,t.number FROM tree JOIN tasks t ON t.id=tree.id''',
            (json.dumps(ids),),
        ):
            found[r['root']].append(dict(r))
        return found

    def approval_block_reason(self, task: dict, children: list[dict]) -> str:
        reasons=[]
        if children:
            reasons.append(
                f"{len(children)} subticket{'s' if len(children) != 1 else ''} "
                f"open: {listed_ids(child['id'] for child in children)}"
            )
        if task['blocked_by']:
            reasons.append(f"waiting on unfinished dependencies: {listed_ids(task['blocked_by'])}")
        return '; '.join(reasons)

    def effective_milestones(self, db: sqlite3.Connection, ids: list[str]) -> dict[str, str]:
        found: dict[str, str] = {}
        for root, milestone in db.execute(
            '''WITH RECURSIVE lineage(root,parent_id,milestone_id,depth) AS (
            SELECT id,parent_id,milestone_id,0 FROM tasks WHERE id IN (SELECT value FROM json_each(?)) UNION ALL
            SELECT l.root,t.parent_id,t.milestone_id,l.depth+1 FROM tasks t JOIN lineage l ON t.id=l.parent_id)
            SELECT root,milestone_id FROM lineage WHERE milestone_id IS NOT NULL ORDER BY depth''',
            (json.dumps(ids),),
        ):
            found.setdefault(root, milestone)
        return found

    def add_hierarchy(self, db: sqlite3.Connection, items: list[dict]) -> None:
        ids = [item['id'] for item in items]
        planned = self.schema_version >= MILESTONES_SCHEMA_VERSION
        milestones = self.effective_milestones(db, ids) if planned else {}
        subtrees = self.subtrees(db, ids)
        for item in items:
            item.setdefault('parent_id', None)
            item.setdefault('milestone_id', None)
            descendants = subtrees[item['id']]
            children = sorted((r for r in descendants if r['parent_id'] == item['id']), key=lambda r: r['number'])
            item['effective_milestone_id'] = milestones.get(item['id'])
            item['child_ids'] = [r['id'] for r in children]
            item['subtask_progress'] = progress(descendants)

    def task_scope(self, db: sqlite3.Connection, key: str | None, project: str, data: dict, *claimant: str) -> None:
        actor = claimant[0]
        token = claimant[1] if len(claimant) > 1 else ''
        for field in ('parent_id','milestone_id'):
            value=data.get(field)
            require(value is None or isinstance(value,str),f'{field} must be an ID or null')
            data[field]=value.strip().upper() if value and value.strip() else None
        parent=data['parent_id']
        if parent:
            require(parent!=key,'A ticket cannot be its own parent',409)
            target=self.task(db,parent)
            require(target['project_id']==project,'Parent and child tickets must belong to the same project')
            require(target['status'] not in TERMINAL,'Reopen the parent before adding or moving subtickets',409)
            self.guard_claim(db,parent,actor,token)
            require(
                parent not in {r['id'] for r in self.descendants(db, key)},
                'Parent relationship would create a cycle',
                409,
            )
        if data['milestone_id']:
            milestone=self.milestone(db,data['milestone_id'])
            if milestone['project_id'] is not None:
                require(
                    project in milestone.get('project_ids', [milestone['project_id']]),
                    'Milestone and ticket must belong to the same project scope',
                )
            require(milestone['status'] not in TERMINAL,'Reopen the milestone before assigning tickets',409)
            if milestone['project_id'] is None:
                db.execute(
                    'INSERT OR IGNORE INTO milestone_projects(milestone_id,project_id) VALUES(?,?)',
                    (milestone['id'], project),
                )
        elif parent:
            inherited=self.task(db,parent)['effective_milestone_id']
            if inherited:
                require(
                    self.milestone(db, inherited)['status'] not in TERMINAL,
                    'Reopen the inherited milestone before assigning tickets',
                    409,
                )

    def milestone(self, db: sqlite3.Connection, key: str, with_tasks: bool = False, show_paused: bool = False) -> dict:
        require(self.schema_version>=MILESTONES_SCHEMA_VERSION,'No milestones in this frozen legacy snapshot',404)
        found = self.milestone_members(db, [key.upper()], show_paused)
        require(bool(found),f'Milestone not found: {key}',404)
        item, member_ids = found[0]
        if with_tasks:
            item['tasks'] = self.tasks_by_id(db, member_ids)
        return item

    def milestone_members(
            self, db: sqlite3.Connection, ids: list[str], show_paused: bool = False
    ) -> list[tuple[dict, list[str]]]:
        rows = {r['id']: dict(r) for r in db.execute(
            'SELECT * FROM milestones WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(ids),))}
        names = {r['id']: r['name'] for r in db.execute('SELECT id,name FROM projects')}
        linked: dict[str, list[dict]] = {key: [] for key in rows}
        for r in db.execute(
            'SELECT mp.milestone_id,p.id,p.name FROM milestone_projects mp JOIN projects p ON p.id=mp.project_id '
            'WHERE mp.milestone_id IN (SELECT value FROM json_each(?)) ORDER BY p.name,p.id',
            (json.dumps(ids),),
        ):
            linked[r['milestone_id']].append({'id': r['id'], 'name': r['name']})
        for key, row in rows.items():
            if not linked[key] and row['project_id'] in names:
                linked[key] = [{'id': row['project_id'], 'name': names[row['project_id']]}]
        snap = milestone_summary.load(db)
        return [self.milestone_member(rows[key], linked[key], snap, show_paused) for key in ids if key in rows]

    @staticmethod
    def milestone_member(
            item: dict, projects: list[dict], snap: milestone_summary.Snapshot, show_paused: bool
    ) -> tuple[dict, list[str]]:
        item.pop('idempotency_key',None)
        item['dispatch_hold']=bool(item.get('dispatch_hold'))
        item['dispatch_hold_active']=is_holding(item)
        item['major_initiative']=bool(item.get('major_initiative'))
        item['scope']='workspace' if item['project_id'] is None else 'project'
        item['project_ids']=[p['id'] for p in projects]
        item['projects']=projects
        if item['project_id'] is None:
            item['project_name']='Workspace'
        else:
            item['project_name'] = next(
                (p['name'] for p in projects if p['id'] == item['project_id']),
                projects[0]['name'] if projects else item['project_id'],
            )
        project_ids = {
            *item['project_ids'],
            *([item['project_id']] if item['project_id'] else []),
            *(r['project_id'] for r in snap.tasks.values() if r['milestone_id'] == item['id']),
        }
        all_tasks = [r for r in snap.tasks.values() if r['project_id'] in project_ids]
        scoped=[r for r in all_tasks if snap.effective(r['id'])==item['id']]
        unassigned_projects=project_ids if item['project_id'] and item['status'] not in TERMINAL else set()
        unassigned=[r for r in all_tasks if snap.effective(r['id']) is None and r['project_id'] in unassigned_projects]
        member_ids=[r['id'] for r in scoped+unassigned]
        item['progress']=progress(scoped+unassigned)
        item['summary']=milestone_summary.summarize(snap,member_ids,show_paused)
        return item, member_ids

    def milestones(self, filters: dict) -> list[dict]:
        if self.schema_version<MILESTONES_SCHEMA_VERSION:
            return []
        require_optional_choice(filters.get('status') or None, MILESTONE_STATES, 'milestone status')
        sql='SELECT id FROM milestones WHERE 1=1'
        args=[]
        if filters.get('project_id'):
            sql+=' AND id IN (SELECT milestone_id FROM milestone_projects WHERE project_id=?)'
            args.append(filters['project_id'])
        if filters.get('scope'):
            require_choice(filters['scope'], MILESTONE_SCOPES, 'milestone scope')
            sql+=' AND project_id IS NULL' if filters['scope']=='workspace' else ' AND project_id IS NOT NULL'
        if filters.get('status'):
            sql+=' AND status=?'
            args.append(filters['status'])
        if filters.get('q'):
            sql+=' AND (title LIKE ? OR description LIKE ?)'
            args.extend(['%'+filters['q']+'%']*2)
        limit, offset = page_numbers(filters, 100, 500)
        with self.connect() as db:
            self.require_project(db,filters.get('project_id'))
            rows = db.execute(
                sql + ' ORDER BY target_date IS NULL,target_date,created_at,id LIMIT ? OFFSET ?',
                [*args, limit, offset],
            )
            return [item for item, _ in self.milestone_members(db, [r[0] for r in rows], not hides_paused(filters))]

    def every_milestone(self, db: sqlite3.Connection) -> list[dict]:
        ids = [r[0] for r in db.execute('SELECT id FROM milestones ORDER BY id')]
        return [item for item, _ in self.milestone_members(db, ids)]

    def milestone_detail(self, key: str, filters: dict | None = None) -> dict:
        with self.connect() as db:
            return self.milestone(db, key, True, show_paused=not hides_paused(filters))

    def milestone_project_ids(self, db: sqlite3.Connection, data: dict, old: dict | None, project: str | None) -> list:
        project_ids=data.get('project_ids',old.get('project_ids') if old else None) or []
        require(
            isinstance(project_ids, list) and all(isinstance(p, str) for p in project_ids),
            'project_ids must be a list of project IDs',
        )
        project_ids = list(
            dict.fromkeys([*([project] if project else []), *[p.strip().lower() for p in project_ids if p.strip()]])
        )
        for project_id in project_ids:
            self.project(db,project_id)
        return project_ids

    def require_own_tickets_closed(self, db: sqlite3.Connection, key: str) -> None:
        tasks=self.milestone(db,key,True)['tasks']
        own_tasks=[t for t in tasks if t['effective_milestone_id']==key]
        require(not any(t['status'] not in TERMINAL for t in own_tasks),
                'Finish or cancel the milestone tickets before closing it',409)

    def save_milestone(self, data: dict, actor: str, key: str | None = None, human: bool = False) -> dict:
        with self.transaction() as db:
            old=self.milestone(db,key) if key else None
            project=old['project_id'] if old else (string(data,'project_id') or None)
            if project is not None:
                self.project(db,project)
            require(not data.get('project_id') or data['project_id']==project,'Milestone project cannot change')
            idem=string(data,'idempotency_key',limit=200) or None
            if not old and idem:
                existing=db.execute('SELECT id,project_id FROM milestones WHERE idempotency_key=?',(idem,)).fetchone()
                if existing:
                    require(
                        existing['project_id'] == project,
                        'Milestone idempotency key belongs to a different project',
                        409,
                    )
                    return self.milestone(db,existing['id'])
            if old:
                require_current_version(data.get('version'), old['version'], 'milestone')
            values, swap_with, activating = milestone_values(old, data, human)
            project_ids = self.milestone_project_ids(db, data, old, project)
            target = milestone_target_date(values)
            if old and values['status'] in TERMINAL:
                self.require_own_tickets_closed(db,old['id'])
            assigned_projects = (
                {r[0] for r in db.execute('SELECT DISTINCT project_id FROM tasks WHERE milestone_id=?', (old['id'],))}
                if old
                else set()
            )
            require(
                assigned_projects.issubset(set(project_ids)),
                'Cannot remove a project that still has tickets assigned to this milestone',
                409,
            )
            now=time.time()
            title=string(values,'title',required=True,limit=300)
            row = {'title': title, 'description': string(values, 'description'), 'outcome': string(values, 'outcome'),
                   'status': values['status'], 'target_date': target, 'dispatch_hold': int(values['dispatch_hold']),
                   'major_initiative': int(values['major_initiative']), 'updated_at': now}
            key, number = (old['id'], old['number']) if old else next_milestone_key(db, project)
            swapped = initiative_slots.claim_slot(db, key, swap_with, actor) if activating else None
            write_milestone(db, key, old, row | {'project_id': project, 'number': number, 'created_by': actor,
                                                 'created_at': now, 'idempotency_key': idem})
            category = work_categories.save_default(db, ('milestones', key), old, values, human)
            restored = initiative_slots.restore_deferrals(db, key, now) if activating and old else None
            db.execute('DELETE FROM milestone_projects WHERE milestone_id=?',(key,))
            db.executemany(
                'INSERT INTO milestone_projects(milestone_id,project_id) VALUES(?,?)', [(key, p) for p in project_ids]
            )
            self.event(
                db,
                None,
                project,
                'milestone_updated' if old else 'milestone_created',
                actor,
                json.dumps(
                    {'milestone_id': key, 'title': title, 'status': values['status'],
                     'dispatch_hold': values['dispatch_hold'], 'work_category': category,
                     'major_initiative': values['major_initiative']}
                    | ({'work_category_from': old.get('work_category')}
                       if old and old.get('work_category') != category else {})
                    | ({'swapped_out': swapped['milestone_id']} if swapped else {})
                    | ({'priorities': restored} if restored and (restored['restored'] or restored['kept']) else {})
                ),
            )
            self.record_rotation(db, swapped, restored, actor)
            saved = self.milestone(db, key)
            if values['major_initiative'] or (old or {}).get('major_initiative'):
                saved['initiative_slots'] = initiative_slots.slot_report(db)
            if restored:
                saved['priorities'] = restored
            return saved

    def record_rotation(self, db: sqlite3.Connection, swapped: dict | None, restored: dict | None, actor: str) -> None:
        if swapped:
            self.event(
                db, None, swapped['project_id'], 'milestone_updated', actor,
                json.dumps({'milestone_id': swapped['milestone_id'], 'status': 'planned', 'dispatch_hold': True,
                            'major_initiative': True, 'paused_for': swapped['paused_for']}),
            )
        for entry in (restored or {}).get('restored', []):
            self.event(
                db, entry['task_id'], entry['project_id'], 'updated', actor,
                json.dumps({'priority': entry['priority'], 'priority_from': entry['from'],
                            'reason': 'restored on approved reactivation of its major factory initiative'}),
            )

    def migrate_major_initiatives(self, db: sqlite3.Connection) -> None:
        name = initiative_slots.MIGRATION
        if db.execute('SELECT 1 FROM one_off_migrations WHERE name=?', (name,)).fetchone():
            return
        detail, events = initiative_slots.wire_decisions(db)
        if 'skipped' in detail:
            return
        for kind, body in events:
            self.event(db, body.get('task_id'), body.get('project_id'), kind, 'schema-migration', json.dumps(body))
        db.execute(
            'INSERT INTO one_off_migrations(name,ran_at,detail) VALUES(?,?,?)', (name, time.time(), json.dumps(detail))
        )

    def record_preflight(self, data: dict, actor: str, now: float | None = None) -> dict:
        now_ts = time.time() if now is None else float(now)
        batch = preflight.validate_batch(data, now_ts)
        with self.transaction() as db:
            return preflight.record(db, batch, actor, now_ts)

    def invalidate_preflight(self, data: dict, now: float | None = None) -> dict:
        now_ts = time.time() if now is None else float(now)
        with self.transaction() as db:
            return preflight.invalidate(db, data, now_ts)
