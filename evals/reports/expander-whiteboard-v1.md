# Expander recall@k on whiteboard-v1

24 tasks. Recall@k: share of the files the fix touches that are in the Expander's top k.

| Retriever | R@1 | R@3 | R@5 |
| --- | --- | --- | --- |
| fused | 0.60 | 0.83 | 0.92 |
| semantic | 0.31 | 0.88 | 0.92 |
| text | 0.48 | 0.75 | 0.92 |
| symbol | 0.00 | 0.00 | 0.00 |

| Task | Relevant | Top 3 (fused) | R@3 |
| --- | --- | --- | --- |
| wb-001 | web/js/backend.js | web/js/app.js, web/js/backend.js, README.md | 1.00 |
| wb-002 | web/js/backend.js | web/js/app.js, web/js/shell.js, web/js/backend.js | 1.00 |
| wb-003 | web/js/shell.js | web/js/shell.js, tests/app.spec.mjs, supabase/schema.sql | 1.00 |
| wb-004 | web/js/app.js | web/js/app.js, README.md, web/index.html | 1.00 |
| wb-005 | web/js/app.js | web/js/app.js, web/index.html, README.md | 1.00 |
| wb-006 | web/js/app.js | web/js/app.js, web/index.html, whiteboard/window.py | 1.00 |
| wb-007 | web/js/app.js | web/index.html, web/js/app.js, whiteboard/window.py | 1.00 |
| wb-008 | web/js/app.js | web/js/app.js, web/index.html, README.md | 1.00 |
| wb-009 | web/js/app.js | web/js/app.js, web/js/model.js, whiteboard/items.py | 1.00 |
| wb-010 | web/js/app.js | web/js/app.js, web/index.html, README.md | 1.00 |
| wb-011 | web/js/backend.js | tests/local-backend.spec.mjs, web/js/shell.js, web/index.html | 0.00 |
| wb-012 | web/js/model.js | web/js/model.js, web/js/app.js, web/index.html | 1.00 |
| wb-013 | web/js/model.js | web/js/app.js, web/js/model.js, web/index.html | 1.00 |
| wb-014 | web/js/util.js | web/js/app.js, web/index.html, whiteboard/window.py | 0.00 |
| wb-015 | web/js/shell.js | web/index.html, README.md, web/js/app.js | 0.00 |
| wb-016 | web/js/backend.js | web/js/backend.js, tests/local-backend.spec.mjs, web/js/shell.js | 1.00 |
| wb-017 | web/js/backend.js | web/index.html, README.md, tests/local-backend.spec.mjs | 0.00 |
| wb-018 | web/js/app.js | web/js/app.js, whiteboard/window.py, web/index.html | 1.00 |
| wb-019 | web/js/app.js | web/js/app.js, whiteboard/window.py, web/index.html | 1.00 |
| wb-020 | web/js/app.js | web/js/app.js, web/index.html, whiteboard/view.py | 1.00 |
| wb-021 | web/index.html, web/js/shell.js | web/js/shell.js, web/index.html, tests/app.spec.mjs | 1.00 |
| wb-022 | web/js/shell.js | web/js/shell.js, web/index.html, tests/app.spec.mjs | 1.00 |
| wb-023 | web/js/shell.js | web/index.html, web/js/app.js, web/js/shell.js | 1.00 |
| wb-024 | web/js/app.js | web/js/app.js, whiteboard/window.py, web/index.html | 1.00 |
