# Carmen Focus (desktop)

Before starting any new feature, read [FEATURE_IMPLEMENT.txt](FEATURE_IMPLEMENT.txt) —
a checklist covering desktop core logic, the local API, Qt UI, chrome/firefox
extension parity, and cross-device sync, so a feature doesn't ship half-done
on one surface.

Before finishing any feature that involved a real design decision, add a
dated entry to [DESIGN_DECISIONS.txt](DESIGN_DECISIONS.txt) — an append-only
log of genuine architectural forks (not routine implementation detail) and
why one path was picked over another. FEATURE_IMPLEMENT.txt's own final
checklist step reminds you of this too.

Sibling repo: `carmen-extension` (C:\Users\Lucas\carmen-extension) has its
own copies of both files, kept in sync with these.

If a design decision here has a counterpart change in `carmen-extension`
(or vice versa) — same bug class, same protocol/contract between the two,
same feature split across both surfaces — add a short cross-reference note
in BOTH repos' DESIGN_DECISIONS.txt pointing at each other's dated entry,
not just the one in the repo you're actually editing. Do this every time,
not just when it's convenient.

## Fix it, don't ask

When you find or are told about a bug, fix it without asking: fix, test, commit, open the PR, merge it into
`main`, update the app folder and relaunch Carmen. Say what you did afterwards.

- Carmen runs from the repo folder: keep that folder on `main` and do the work in a worktree under `.wt/`.
- Relaunch outside Claude (`Invoke-CimMethod Win32_Process Create` on `supervisor.py --autostart`), after
  stopping the old supervisor first.
- This does not cover deleting files or user data: still ask for those.
- Before calling a screen fixed, run through its actions in combination (see `tests/test_review_flows.py`),
  not just the lines you changed.
