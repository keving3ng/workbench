#!/usr/bin/env python3
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench.store import Store

root = Path(os.getenv('DATA_DIR','data'))
stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
print(Store(root/'workbench.db').backup(root/'backups'/f'workbench-{stamp}.db'))
