'use strict';
(function (root) {
  const KIND_LABELS = { proposal: 'Proposal', research: 'Research', decision: 'Decision', memory: 'Project memory' };

  function documentKindLabel(kind) {
    return KIND_LABELS[kind] || 'Document';
  }

  function buildEntries(groups, filter) {
    const entries = [];
    groups.forEach(group => {
      if (filter !== 'tasks') {
        group.documents.forEach(doc => {
          const entry = { key: doc.id, type: 'document', group, document: doc, task: group.task, project_name: group.project_name };
          entries.push(entry);
        });
      }
      if (group.task && !group.task_blocked && filter !== 'documents') {
        const entry = { key: group.task.id, type: 'task', group, task: group.task, project_name: group.project_name, documents: group.documents };
        entries.push(entry);
      }
    });
    return entries;
  }

  const REASON_LABELS = { decision: 'Decision needed', security_close: 'Security close', proposal_review: 'Proposal review' };

  function reviewReasonText(task) {
    const label = REASON_LABELS[task.review_reason];
    if (!label) return '';
    return task.review_question ? `${label}: ${task.review_question}` : label;
  }

  function entryTitle(entry) {
    return entry.type === 'task' ? entry.task.title : entry.document.title;
  }

  function create(deps) {
    const { el, layout } = deps;

    function documentLinks(item, rest) {
      if (!item.documents.length) return;
      rest.push(el('p', 'Decide the attached documents first; they are in this queue.', 'review-notice'));
      item.documents.forEach(doc => {
        const link = el('button', `${doc.title} · revision ${doc.revision}`, 'task-document');
        link.onclick = () => {
          if (!deps.selectDocument(doc.id)) deps.openDocument(doc);
        };
        rest.push(link);
      });
    }

    function draftButtons(drafts, rest) {
      if (!drafts.length) return;
      const notice = 'The agent attached documents it never submitted. Submit each one for review, then decide it here before approving the task.';
      rest.push(el('p', notice, 'review-notice'));
      drafts.forEach(draft => {
        const submit = el('button', `Submit for review: ${draft.title} · revision ${draft.revision}`, 'primary');
        submit.onclick = () => deps.submitDraft(draft, submit);
        rest.push(submit);
      });
    }

    function otherDrafts(drafts, rest) {
      if (!drafts.length) return;
      rest.push(el('p', 'Added after this question was asked, not part of this approval', 'review-notice'));
      drafts.forEach(draft => {
        const link = el('button', `${draft.title} · ${draft.created_by}`, 'task-document');
        link.onclick = () => deps.openDocument(draft);
        rest.push(link);
      });
    }

    function taskCard(item) {
      const task = item.task;
      const header = [el('p', `Task review · ${item.project_name || task.project_id}`, 'review-kind-line'), el('h2', task.title)];
      header.push(el('p', `Submitted by ${task.claim_owner || task.created_by} · ${deps.time(task.updated_at)}`, 'review-who'));
      header.push(el('p', `${task.id} · ${deps.workTypes[task.work_type || 'planned']}`, 'review-meta'));
      const why = reviewReasonText(task);
      if (why) header.push(el('p', why, 'review-reason'));
      const rest = [];
      if (task.result) {
        const body = deps.collapsible(deps.markdown(task.result), task.result.length, 'task:' + task.id);
        rest.push(el('h3', 'What was done', 'review-section-title'), body);
      }
      if (task.description) {
        const details = el('details', '', 'review-description');
        details.append(el('summary', 'Task description'), el('div', task.description, 'review-copy'));
        rest.push(details);
      }
      documentLinks(item, rest);
      const drafts = item.group.drafts || [];
      draftButtons(drafts, rest);
      otherDrafts(item.group.other_drafts || [], rest);
      const open = el('button', 'Open full task details', 'text-button');
      open.onclick = () => deps.openTask(task.id);
      rest.push(open);
      const decision = deps.decisionForm({ kind: 'task', task, blocked: item.documents.length > 0 || drafts.length > 0 });
      return layout.arrange({ header, decision, acceptance: layout.acceptanceSection(el, task.acceptance), rest });
    }

    function documentCard(item) {
      const doc = item.document;
      const header = [el('p', `${documentKindLabel(doc.kind)} review · ${item.project_name}`, 'review-kind-line'), el('h2', doc.title)];
      header.push(el('p', `Submitted by ${doc.created_by} · ${deps.time(doc.updated_at)}`, 'review-who'));
      header.push(el('p', `${doc.id} · revision ${doc.revision}${item.task ? ` · task ${item.task.id}` : ''}`, 'review-meta'));
      const rest = [];
      if (doc.newer_draft) {
        const notice = `An agent has since written revision ${doc.newer_draft}. This decision covers revision ${doc.revision} only.`;
        rest.push(el('p', notice, 'review-notice'));
      }
      if (item.task) {
        const taskLink = el('button', `Part of ${item.task.id}: ${item.task.title}`, 'text-button');
        taskLink.onclick = () => deps.openTask(item.task.id);
        rest.push(taskLink);
      }
      const content = el('div', undefined, 'review-document-content');
      content.append(el('p', 'Loading document…', 'muted'));
      rest.push(content);
      deps.loadContent(doc, content);
      const openDoc = el('button', 'Open revision history', 'text-button');
      openDoc.onclick = () => deps.openDocument(doc);
      rest.push(openDoc);
      const decision = deps.decisionForm({ kind: 'document', document: doc });
      return layout.arrange({ header, decision, acceptance: layout.acceptanceSection(el, item.task?.acceptance), rest });
    }

    function cardContents(item) {
      return item.type === 'task' ? taskCard(item) : documentCard(item);
    }

    return { cardContents };
  }

  const api = { create, buildEntries, entryTitle, documentKindLabel, reviewReasonText };
  root.WorkbenchReviewCard = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
