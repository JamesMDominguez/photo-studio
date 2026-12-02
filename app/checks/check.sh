#!/bin/zsh
# Photo Studio checks. Run after changing the editor or the edit math:
#   app/checks/check.sh
# 1. Syntax: catches mistakes (like two helpers with the same name) that
#    would stop the editor page from loading.
# 2. Preview vs export: the live preview and full-size exports must match.
cd "$(dirname "$0")/.." || exit 1
fail=0
for f in web/*.js; do
  node --check "$f" || fail=1
done
/usr/bin/python3 -c "import ast; [ast.parse(open(f).read(), f) for f in ('server.py', 'render.py', 'prepare.py', 'segments.py', 'people.py', 'cleanup.py', 'delivery.py', 'taste.py', 'store.py')]" || fail=1
[ $fail = 0 ] && echo "ok   syntax (web/*.js, *.py)"
# 1b. The React pages build (web/react → web/dist).
(cd .. && npm run build --silent >/dev/null 2>&1) && echo "ok   react pages build" || { echo "FAIL react pages build (npm run build)"; fail=1; }
nice -n 5 /usr/bin/python3 checks/parity.py || fail=1
/usr/bin/python3 checks/store_test.py | grep -v "^ok" ; [ ${pipestatus[1]} = 0 ] && echo "ok   store (made-up client and copies of real clients)" || fail=1
[ $fail = 0 ] && echo "All checks passed." || echo "Some checks FAILED."
exit $fail
