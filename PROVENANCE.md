# Provenance

Fork of **mzkmnk-labs/t3-muse** v2.0.0, MIT License (see LICENSE,
copyright retained).
Upstream commit pinned: `93ec71edb8b1404f1fccf055128784a48348e874`
Archive: codeload.github.com/mzkmnk-labs/t3-muse/tar.gz/<commit>
Archive sha256: 270b0c4ac8cd6c1010eb04ba7159e41da41ab1f88728ef85a040edad20171f0a
Audit before fork: workspace/custom-skills/t3_muse_audit/AUDIT.md
(2026-12-27, read-only, nothing installed/executed upstream).

Taken as-is (then patched, see README diff list):
bridge/bridge.py, bridge/notify.py, tools/t3a.py, tools/t3r.py,
tools/t3w.py and their test suites.
Not taken: npm installer, launchd plists, restart-bridge.sh,
upstream skills, setup.md, docs/translations.
New in fork: bridge/approvals.py, systemd units, install.sh,
skills/t3-ubuntu-*, docs/, tests/test_approvals.py.
No auto-update, no upstream sync. Updates = manual re-audit + diff.
