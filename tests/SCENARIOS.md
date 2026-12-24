# Scenarios: Pantalytics Apps (`pan_apps`)

The user stories this module promises, one line per flow, derived from the
README and `docs/plans/` (not from the code). Cross-repository flows (Mail Pro
on pan_apps, the hosting agent, the panel) are also in
`docs/plans/platform-scenarios.md` in odoo-mcp-pro-admin.

Kinds: happy, edge, error, rights, version (18/19/20), upgrade, UI.
Proof: **test** = `pan_apps/tests` via `tools/ci_test.sh` (official image, no
Chrome, so tours skip); **e2e** = `tools/e2e_self_hosted.sh` (CI, stub
platform, real GitHub downloads); **pw** = Playwright
(`tools/e2e_mail_pro_activate.sh`, by hand); **api** = a script against a
running platform; **hurried** = someone who does not know the UI.
Status: ✓ proven, ✗ known gap, ? unproven.

Baseline 2026-12-16 (branch claude/sweet-gates-fdzkqg, 19.0.1.15.0): see the
last section.

## Apps without the noise (curated-store.md, step 1)

| Flow | Kinds | Proof | Status |
|---|---|---|---|
| An administrator opens Apps and sees Odoo's apps and ours, nothing technical | happy, UI | test `test_curated` | ✓ |
| Developer mode shows Odoo's full list and the links to apps.odoo.com | edge, rights | test `test_curated` | ✓ |
| A search in Apps that finds nothing offers Find More Apps | edge, UI | test `test_apps_icon` | ✓ |
| Upgrading pan_apps gives the Apps tile the icon of now, also where Odoo stored an older one | upgrade | by hand: 19.0.1.21.0 upgraded to 19.0.1.23.0, the stored picture is the new file | ✓ |
| Uninstalling pan_apps gives Apps its own icon and text back | upgrade | test `test_apps_icon` | ✓ |
| Activate on an app whose code came with another app's repository fetches the modules it still needs (Dutch bookkeeping after Open Accounting) | edge | test `test_pan_apps` | ✓ test (19.0.1.21.1); hosted: failed on 19.0.1.21.0 (2026-12-24) |
| A hurried user finds an app by searching, not browsing | UI | hurried | ✓ hurried (verify iteration 3, 19.0.1.18.0, a fresh agent on the screen only: searched in Apps, Find More Apps, Connect, approve, back with the words still in the box and the search run; 3 clicks, confusion 1, paused at "Signed In" where it expected "Connected"); ✓ test + pw (stable pass, 19.0.1.19.0: after Connect the line reads "Connected. This Odoo is connected to company-a.com.", 1440 and 390 px) |

## Find, read about and install an app (curated-store.md steps 2, 3; README)

| Flow | Kinds | Proof | Status |
|---|---|---|---|
| Find More Apps lists Pantalytics, Reviewed, OCA and Unreviewed apps for this version, installed ones marked | happy, UI | test `test_store_search`; tour skips in CI | ✓ test, ? browser, ✓ api (iteration 3: connected, the search answers in 0.0 s; ✗ a second search of the same Odoo within 1 s, a second tab or another administrator, reads "Too many requests at once. Try again in a few seconds.") |
| Not connected, Find More Apps says "Connect this Odoo to Pantalytics to search more apps." with Connect, which opens the approval page and comes back to Find More Apps (19.0.1.17.0), and asks nothing else; a non-administrator reads "Ask an administrator to add apps." with no Try again | edge, rights | test `test_store_search` | ✓ test (19.0.1.16.0), ✓ pw (not connected: message and Sign In, no Try again), ✓ api (a non-administrator gets the sentence with `final`; iteration 2 again, not connected gives `connect`), ✓ pw (iteration 2 verify, 1440 and 390 px: Connect opens the approval page, approve, back on Find More Apps; the notice there says "Signed In", not "Connected"), ✓ hurried (iteration 2 verify, a fresh agent on the screen only: 4 clicks, confusion 1, found Find More Apps by guessing; then every search said "No apps match your search", also before typing, and "Install from the Pantalytics panel." left it unsure where to install), ✓ pw (verify iteration 3, 19.0.1.18.0, 1440 and 390 px: from an Apps search that found nothing, Find More Apps opens with the same words and keeps them through Connect; "No apps match your search." only after words were typed); ✗ pw (verify iteration 3): "To install, open this Odoo in your Pantalytics account." shows under the box also when nothing matched and when the page opens empty, so the only line on screen is about installing nothing; ✓ test + pw (stable pass, 19.0.1.19.0: the hint shows only above results; the page opened empty and "No apps match your search." show no hint, 1440 and 390 px. Above real results not walked: the local platform has no store index), ✓ api (iteration 3: not connected, revoked and Waiting all give `connect`; a non-administrator gets `final`) |
| An app page shows rating (from 5), installs, size, screenshots, What's New | happy, UI | test `test_listing` | ✓ test, ? browser |
| Our app page shows price, plan, usage and Manage plan (administrators) | happy, rights | test `test_listing` | ✓ test, ? platform sends `listing` |
| Install on an Odoo we host shows what the app takes, installs it, row says Installing after a reload | happy, UI | test `test_store_robust`, contract file shared with the platform | ✓ test, ? api (no host locally; on an Odoo we do not host, plan and install refuse with a sentence), ✓ test (19.0.1.17.0: the dialog takes the row's name; the tour checks the title but skips in CI), ? pw (the local platform has no store index, so no row to open), ? api (iteration 3: still no host locally; the plan refuses with the not-hosted sentence) |
| An unreviewed app asks to confirm first | rights, UI | test `test_store_robust` (plan) | ✓ test, ? browser |
| A failed install says why and offers Install again | error | test `test_store_robust` | ✓ |
| The platform does not answer in time: plain sentence, maybe under way | error | test `test_store_robust` | ✓ test, ✓ api (20 s, "could not be reached" on connect, sync, search, sign-in; iteration 2 also Ideas, the install plan and the heartbeat), ✓ api (iteration 3, 25 s stand-in: Find More Apps 20.0 s, Try again and the install plan 20.0 s each with "could not be reached", Ideas 5.0 s with its notice, Sign Out 20.0 s and signed out here; Find More Apps still waits the full 20 s) |
| Two tabs click Install on the same app | edge | test `test_store_robust` (own cursor) | ✓ |
| Activate on a second app while the server installs the first: it waits its turn; two ticked at once both install | hurried | test `test_wait_turn`, by hand | ✓ test, ✓ by hand (19.0.1.25.0, an Odoo on a hosting agent: second app 5 s after the first, both installed after 94 s; two ticked, both after 86 s) |
| Activate on a store app and an app of Odoo's together: Odoo's is installed, then ours; where ours cannot go, nothing is | hurried | test `test_wait_turn`, by hand | ✓ test, ✓ by hand (19.0.1.25.1, an Odoo on a hosting agent) |
| Every platform refusal reads as a sentence, no codes, in Odoo's warning (not the error dialog) | error, UI | test `test_store_robust`, `test_pan_apps`, `test_plain_errors` | ✓ test (19.0.1.16.0: one sentence for an unknown answer, the code to the log; our refusals carry `exception_class` UserError), ✓ pw (a refused proposal opens "Odoo Warning" with the sentence and Close, no details or traceback, desktop and phone), ✓ api (iteration 2: a platform address without `/admin` (404 everywhere) and one that answers 502 with HTML both read "Pantalytics could not do this right now", the code in the log; not hosted, a bad module name, a too short idea title each have their own sentence), ✓ api (iteration 3: a 502 page and a 302 elsewhere read one sentence at once); ✗ api (iteration 3): a 200 web page (an address that points at a website, or a proxy that mangles the body) is read by the store sync as a platform with no apps: our five apps are deleted from Apps (an installed one would become a plain module), the Ideas list is emptied, Add from GitHub and the GitHub row come back on an Odoo we do not host, no error, last sync stamped. The next good sync puts it back; ✓ api (verify iteration 3, 19.0.1.18.0: a 200 web page for Refresh in Apps, Refresh in Ideas, opening Ideas and Find More Apps reads "Pantalytics sent an answer this Odoo cannot read. Try again in a minute."; our 6 apps and the ideas stay, the link stays connected) |
| A copy (neutralized or staging) installs nothing and says so | rights | test `test_pan_apps`, `test_self_install` | ✓ |

## Self-hosted Odoo (self-hosted.md "Done when")

| Flow | Kinds | Proof | Status |
|---|---|---|---|
| Pantalytics Apps lists our apps without an account | happy | e2e `catalog.py` | ✓ e2e, ? api (the read at install met a wrong stand-in address and nothing showed until a sync) |
| Activate on a free app installs it in one step, no sign-in | happy | e2e `install_free.py`, test, `test_plain_errors` | ✓ e2e, ✓ test (19.0.1.16.0: GitHub unreachable says to check github.com, the exception goes to the log), ✓ pw (the sentence on the app page, the reason in the log); ✓ test (19.0.1.17.0: an answer from GitHub says it does not have this version), ✗ the same sentence for a 5xx or 429 from GitHub, where "does not have this version" is wrong |
| Activate on a paid app asks to connect, then installs by itself; the approval lands on the app's own page, where it shows Installing | happy | e2e `install_paid.py`, test `test_pan_apps`; pw by hand | ✓ e2e, ✓ test (back to `/odoo/apps/<id>`, 19.0.1.16.0), ✓ pw (stub platform: Activate on Mail Pro, approve, back on Mail Pro's page in the same session), ✓ e2e `e2e_mail_pro_activate.sh` on 18, 19 and 20 (19.0.1.23.1: the page says Installing instead of Activate and turns into installed without a reload) |
| A newer release arrives by itself; Update is there until then or when it failed | happy, upgrade | e2e `update.py`, test | ✓ |
| A download that is not the catalog's commit is refused on the card | error | e2e `verify_refused.py`, test | ✓ |
| AI Pro installs its Python packages, asks for a restart, then finishes | happy, edge | e2e `install_ai.py`, `after_restart_ai.py` | ✓ |
| Another database on the same data_dir: nothing changes and the card says why | edge, error | test `test_self_install` | ✓ test, ? e2e |
| Odoo.sh: Activate says which repository and branch to add as a submodule | edge | test | ✓ |
| The same on Odoo 18 and 20 | version | CI on the 18.0 / 20.0 branches | ? not run from main |
| Anonymous count on install; off switch in Settings | happy, rights | test | ✓ |
| An app placed by hand that is older than the catalog's version links to the new one | upgrade | test `test_checking` | ✓ test, ✓ by hand |

## Connect this Odoo, and who is signed in (per-person-sign-in.md)

| Flow | Kinds | Proof | Status |
|---|---|---|---|
| Our build pairs a new Odoo itself (accept_key) | happy | test `test_pan_apps` | ✓ test, ✓ api (accept_key with a real key; a malformed or unknown key refused; iteration 2 again, and Mail Pro's plan comes back with it); the build itself not run, ✓ api (iteration 3: malformed and 200-character keys refused with a sentence; an unknown key gives `invalid` and "no longer recognises this Odoo"; the good key back is active at once) |
| Settings, Pantalytics row starts the pairing; approval lands back on the screen it started from | happy, UI | test `test_connect`, `test_connections` | ✓ test, ✓ api (start, approve, 303 back, key collected; two returns at once give one key), ? pw, ✗ api (iteration 2): Connect pressed twice (two tabs), the first page approved: the way back lands on Apps without a word and the Odoo stays waiting; pressing the row again starts a third pairing. A way back within 5 s of an earlier check meets the platform's `too_soon` and also lands without the key; ✓ api + pw (iteration 2 verify, 19.0.1.17.0): Connect twice gives the same page; a way back 0 s after a check waits 5 s and is connected; leaving the page unapproved lands with "Not connected yet", and the row then opens the same page. The notice is gone after about 4 s, ✓ api (iteration 3: approve, back on /odoo/settings in 0.1 s, a second way back lands on Apps without a word); ✗ api (iteration 3): Connect on an Odoo that is already connected (a stale tab) sets it Waiting at once: Settings, Find More Apps and Ideas say Not Connected until the page is approved or the daily check runs; approving makes a new installation and revokes the old key. Pressing Approve again on an approved page says "That code is not valid or has expired" (platform); ✓ api (verify iteration 3, 19.0.1.18.0: Connect and the Settings row on a connected Odoo reload and start nothing, the platform has one installation; the way back while the platform answers a 502 page or a redirect keeps the pairing with "Not connected yet", and once it answers the Odoo is connected; an approval collected elsewhere says "The approval did not reach this Odoo. Connect again."); ✗ api (verify iteration 3): the way back while the platform answers after 25 s lands in 20 s with "Pantalytics could not be reached", but the platform still handed the key to that abandoned call, so the next way back says "The approval did not reach this Odoo. Connect again." and the approval is lost (asked of odoo-mcp-pro-admin: let the same pairing collect its key again for a short while); stable pass: still the platform's (`collect_key` hands the key once); a longer wait here only moves the edge, so nothing changed in pan_apps, re-asked in the handoff |
| The Pantalytics row names the workspace | UI | test (only when Mail Pro's entitlement names it) | ✗ api: "Connected" until Mail Pro is installed and carried, then "company-a.com" (iteration 2 and its verify the same: pan_apps' own signed answer has no `workspace_name`, asked of odoo-mcp-pro-admin), ✗ api (iteration 3: still "Connected"; pan_apps' own signed answer still has no `workspace_name`), ✓ test + pw (stable pass, 19.0.1.19.0, platform 7415257: pan_apps alone, the row reads "company-a.com"; no name in the answer reads "Connected") |
| A restored database (new uuid) is told to connect again | edge, error | test (`wrong_database` refusal), `test_settings_rows` | ✓ test (19.0.1.16.0: a signed answer for another database reads as not connected, the row offers Connect), ✓ api + pw (database.uuid changed: Settings reads Not Connected), ✓ api (iteration 2: Find More Apps and Try again pass the platform's sentence "belongs to another database", Ideas asks to sign in), ~~✗ Add from GitHub answers from the stored "not hosted"~~ ✓ api (iteration 2 verify, 19.0.1.17.0: Find More Apps, Add from GitHub, the GitHub row and Ideas all ask to connect; `entitlement()` gives nothing), the link stays `active` underneath until Connect |
| The same database restored at another address is told to connect again; the first one stays connected; Connect moves it | edge | test `test_address`, by hand | ✓ test, ✓ by hand (19.0.1.25.0, pg_dump of a connected database, platform on this machine) |
| Settings say Checking while the last answer has ended | error, UI | test `test_checking` | ✓ test, ✓ browser (1440 and 390) |
| Sign In from Preferences, tab Pantalytics; pairs first when needed | happy, rights | test `test_person` | ✓ test, ✗ api: the approval page never sends the browser back (platform side, asked of odoo-mcp-pro-admin; the return route here already collects the key; iteration 2 still a 200 with no Location), ✓ api (iteration 2 verify: the platform now 303s back; Sign In twice gives one page; approved, back and signed in after the 5 s wait; unapproved, "Not signed in yet"), ✓ api (iteration 3, a second administrator: two presses give one page; approved, signed in after the 5.1 s wait; a non-administrator and another user's record refused); Sign In pressed again once signed in (a stale tab) opens a new approval page |
| Sign Out revokes the person key, also when the platform is down | happy, error | test `test_person` | ✓ test, ✓ api, ✓ api (iteration 3: Pantalytics silent for 25 s, signed out here after 20.0 s, the failure in the log) |
| A non-administrator reads no key and sees no tab | rights | test `test_person` | ✓ test, ✓ api (connect, accept_key, sign-in, link and ideas all refused), ✗ api (iteration 2): a plain internal user can press Activate on one of our apps (`button_immediate_install`) and Update (`action_pan_update`): both queued, and the cron started the download as the system. Odoo's own Install answers Access Denied for the same user; ✓ api (iteration 2 verify, 19.0.1.17.0: Activate and Install refused by Odoo's rights, Update and Try again with "Only an administrator can install or update apps.", nothing queued), ✓ api (iteration 3: Connect, accept_key, Disconnect, the install plan, Update, Try again, Propose and Sign In refused; the install plan's refusal says "change the connection", not "install apps") |
| Calls name the acting administrator, crons name nobody | rights | test `test_person` | ✓ |
| A partner administrator signs in and is admitted | rights | platform tests only | ? |
| Disconnect, and the platform revoking the Odoo | happy, error | test `test_pan_apps`, `test_carried`, `test_settings_rows` | ✓ test, ✓ api (a new pairing revokes the old key: 403 `revoked`); Disconnect is the connected Pantalytics row in Settings, after a confirmation (19.0.1.16.0), and ~~tells the platform nothing~~ ends the pairing there (`link/end`, 19.0.1.19.0); ✓ pw (desktop and phone), ✗ hurried (iteration 2 verify, a fresh agent: Disconnect and connect again done in 7 clicks, confusion 3: looked under the avatar menu first, a "GitHub, Not Connected" row it had never seen appeared after Disconnect, and Settings' Save and Discard made it wonder whether to save), ✓ hurried (verify iteration 3, 19.0.1.18.0, a fresh agent: Disconnect and connect again in 6 clicks, confusion 1, no GitHub row any more; paused because the Not Connected row has no Connect button and only the row itself opens the approval page); ✓ api (iteration 2: Mail Pro's plan goes with it), ✗ api: the old key still works at Pantalytics after Disconnect (heartbeat 200, active, a minute later; needs a revoke route on the platform); ✓ pw (iteration 2 verify, 1440 and 390 px: Disconnect is a red row of its own under the switches, behind the same confirmation), ✓ api (iteration 3: Disconnect twice is harmless; after the daily check a revoke reads Not Connected everywhere); ✗ api (iteration 3): revoked at Pantalytics during the day, every store call says "Pantalytics disconnected this Odoo. Connect it again in Settings, Pantalytics Apps." while Settings still says Connected with only Disconnect (the refusal's status write is rolled back with it) until the daily check; ✓ api (verify iteration 3, 19.0.1.18.0: revoked at Pantalytics, one search in Find More Apps gives the sentence with Connect and Settings reads Not Connected at once; Refresh in Apps and in Ideas say "Not connected" and reload; opening Ideas says why); ✗ api (iteration 3): the key Disconnect dropped still gets a signed active answer from Pantalytics 61 s later; ✓ test + pw (stable pass, 19.0.1.19.0, 1440 and 390 px against the local platform: after Disconnect the dropped key's heartbeat 61 s later is signed `revoked`; Pantalytics answering 502 disconnects here in 3 s with "This Odoo is disconnected, but Pantalytics could not be reached and still lists it as connected." and that key stays active there; a neutralized copy with production's key does not end production's pairing) |
| The key and person keys are stored encrypted, a copy cannot use them | rights | none | ✗ stored as plain text (pan-apps-as-base.md item 5) |

## Pantalytics base for other apps (pan-apps-as-base.md)

| Flow | Kinds | Proof | Status |
|---|---|---|---|
| One heartbeat a day carries every app's section and keeps each signed answer | happy | test `test_carried` | ✓ test, ✓ api (`mail_pro` signed answer kept); ✓ api (iteration 2: a second check within 60 s, platform 429 `too_soon`, leaves no error), ✓ api (iteration 3, pan_apps alone: a check within 60 s changes nothing; after a revoke the next check gives Disconnected at Pantalytics) |
| An unsigned, foreign or expired answer is not kept | error, rights | test `test_carried` | ✓ |
| A section hook that fails does not stop the heartbeat | error | test `test_carried` | ✓ |
| Mail Pro reads its plan from pan_apps (`entitlement('mail_pro')`) | happy | pw `e2e_mail_pro_activate.sh` | ✓ api (iteration 2: Mail Pro 19.0.60.1.0 beside pan_apps, one daily check: `pan.mail.license` active with pan_apps' valid_until), pw not run |
| A database paired through Mail Pro stays paired after the upgrade, no clicks | upgrade | none | ✗ Mail Pro keeps its own key; no key move into pan_apps |
| Upgrade from the last pan_apps release on a paired database | upgrade | `tools/ci_test.sh --mode=upgrade` (CI job `upgrade`: the release branch, then `-u` and the suite; not paired) | ✓ CI (unpaired), ✓ api by hand (19.0.1.14.0 paired, `-u` to 19.0.1.15.0: key, sync, Settings, Preferences kept) |

## Add from GitHub (custom-apps.md)

| Flow | Kinds | Proof | Status |
|---|---|---|---|
| Add an unlisted app: a public repository, any administrator; the dialog says added and closes before Odoo restarts | happy, UI | test `test_connections`, by hand | ✓ test, ✓ by hand (19.0.1.25.1, an Odoo on a hosting agent) |
| A private repository uses the workspace's GitHub, else says where to connect it | rights, error | test `test_person`, `test_connections` | ✓ |
| Hidden where the platform does not add repositories | edge | test `test_connections` | ✓ test, ✓ api (`repo_add: not_hosted`; the test fakes 409, the platform answers 200; iteration 2: Add says "does not host this Odoo"), ✓ api (iteration 3: `repo_add: not_hosted` kept, the GitHub row hidden), ✗ after the 200-web-page sync above, both come back |

## Ideas (multiplayer-apps.md)

| Flow | Kinds | Proof | Status |
|---|---|---|---|
| Administrators read ideas, propose one (about one of our apps, a new app or Odoo itself), see close ones first | happy, rights | test `test_ideas` (the stand-in refuses a body without `about`, as the platform does; Propose through call_kw as the button sends it) | ✓ test (19.0.1.16.0), ✓ pw (stub that refuses a body without `about`: the dialog asks About first, Propose without it says "Missing required fields", with "A new app" the idea opens), ✓ api (iteration 2: proposed, the same title again shows it as similar), ~~✗ api: two Propose clicks at once read as "similar"~~ ✓ test (19.0.1.17.0: the replay opens the idea it made), not re-walked; ✗ shared golden example (asked of the platform), ✓ api (iteration 3: proposed and opened; a free workspace refused with the upgrade sentence; no About refused), ✗ api (iteration 3): two Propose presses at the same moment make one idea at Pantalytics, and the second press opens Odoo's error "The operation cannot be completed: An idea is shown once." |
| One vote a week; a refused vote says why | happy, error | test `test_ideas` | ✓ test, ✓ api (iteration 2, workspace on a paid plan: vote counted, a second says "already voted this week"), ~~✗ api: the replayed vote reads "already voted"~~ ✓ test (19.0.1.17.0: read as counted when the list says so), not re-walked, ✓ api (iteration 3: counted; a vote for another idea the same week says when the next opens) |
| A copy reads but never proposes or votes | rights | test `test_ideas` | ✓ |
| Ideas is visible on every paired Odoo, while the handover calls it not live | UI | none | ? decision for Rutger |
| Ideas on a phone shows cards: title, state, votes; Propose on top | UI | pw, hurried | ✓ pw (verify iteration 3, 19.0.1.18.0, 390 px: cards, Propose, Refresh in the action menu; at 1440 px the list, now with a list/cards switch), ✓ hurried (a fresh agent read the votes of an idea on a phone in 3 taps, confusion 1: its own wrong first tap on the user menu) |
| Ideas opens when Pantalytics is slow or this Odoo is not connected | error, UI | test `test_ideas` | ✓ api + pw (iteration 2 verify: platform paused, the list after 5.0 s with "Ideas may be out of date"; not connected, an empty list that says to connect), ✓ api (iteration 3: 5.0 s with the notice; a 502 or a redirect at once; revoked during the day, the notice says why); ✗ api (iteration 3): two tabs opening Ideas at the same moment while an idea this Odoo has not shown yet exists: one gets "An idea is shown once." (3 of 3 runs); ✓ api (verify iteration 3, 19.0.1.18.0: two tabs at once, 3 of 3 runs, both open Ideas, one row) |

## Settings and switches

| Flow | Kinds | Proof | Status |
|---|---|---|---|
| Settings, section Apps (under General Settings), Pantalytics Apps: connections on top, then Anonymous Usage; no switch for updates and no explaining text | UI | test `test_connections`, `test_settings_rows` | ✓ test (19.0.1.21.0) |
| Updates are always on: a server where they were switched off before is told to turn them on; a refusal does not stop the sync | happy, error | test `test_pan_apps` | ✓ test (19.0.1.21.0), hosted path not run against the real platform |

## Baseline 2026-12-16

- Lint: `ruff check .` and `ruff format --check .` (ruff 0.16.9): pass.
- Version bump against origin/main: unchanged, pass.
- Suite: `tools/ci_test.sh` on `odoo:19.0`: 0 failed, 0 errors of 295 tests in 2m11s. The two browser tours (`TestStoreSearchTour`) skip: no websocket-client/Chrome on the image, so no browser runs in CI.
- Not run this pass: `tools/e2e_self_hosted.sh`, `tools/e2e_mail_pro_activate.sh`.

## API walk 2026-12-16 (improve iteration 1)

- Stack: this branch in `odoo:19.0` with Mail Pro on the path, against
  odoo-mcp-pro-admin running locally (dev login, its own Postgres and signing
  key); `PAN_APPS_SERVER_URL` must end in `/admin` there (Caddy rewrites
  `/api/v1/*` in production). Edge cases through stand-ins at the HTTP
  boundary: a server that answers after 25 s, one that answers 502 with an
  HTML page, a closed port, and a plain-http public address.
- Suite: `tools/ci_test.sh` 0 failed, 0 errors of 295 tests (tours skip).
- Not run: an Odoo we host (no hosting agent), real GitHub downloads (TLS
  interception in this sandbox), Odoo 18 and 20, the browser.

## Verification of iteration 1 (2026-12-16, 19.0.1.16.0)

- Suite: `tools/ci_test.sh` 0 failed, 0 errors of 311 tests; `--mode=upgrade`
  (origin/19.0 at 19.0.1.15.0, then `-u`) 0 failed of 311. ruff check and
  format pass; version bump 19.0.1.15.0 -> 19.0.1.16.0.
- Stack: this branch in `odoo:19.0`, the e2e stub platform (signing) behind a
  stand-in for the store, ideas and refusal routes; Playwright at 1440 and
  393 px. Screenshots: `shots/odoo-pantalytics-app-store/iter1-verify/`.
- Walked: Settings rows not connected and connected, Disconnect with its
  confirmation, Find More Apps not connected and connected, the install
  dialog, Ideas (Propose with and without About, a refusal in Odoo's
  warning), a restored database (new database.uuid), Activate on a paid app
  through the approval back to its page and the GitHub download failure on
  the card, a non-administrator's search over the API.
- No revert: every fix holds on screen. Open: the install dialog's
  technical title, the download sentence for a GitHub 404, the restored
  database on Find More Apps and Add from GitHub, the Disconnect row.

## API walk 2026-12-16 (improve iteration 2, 19.0.1.16.0)

- Suite: `tools/ci_test.sh` 0 failed, 0 errors of 311 tests (tours skip).
- Stack: this branch and Mail Pro 19.0.60.1.0 in `odoo:19.0`, against
  odoo-mcp-pro-admin running locally (dev login, its own Postgres, a stand-in
  for Zitadel's introspection, the workspace set to a paid plan in its local
  database for Ideas). Edge cases through stand-ins at the HTTP boundary: an
  answer after 25 s, a 502 with HTML, the platform without `/admin` (404), and
  the production signing key against the local platform.
- Not run: an Odoo we host (no hosting agent), real GitHub downloads (TLS
  interception here), Odoo 18 and 20, the browser.

## Verification of iteration 2 (2026-12-16, 19.0.1.17.0)

- Suite: `tools/ci_test.sh` 0 failed, 0 errors of 325 tests; `--mode=upgrade`
  (origin/19.0, then `-u`) 0 failed of 325. ruff check and format pass.
- Stack: this branch alone in `odoo:19.0` (no Mail Pro), odoo-mcp-pro-admin
  running locally (dev login, its own Postgres, an introspection stand-in).
  Playwright at 1440 and 390 px; screenshots in
  `shots/odoo-pantalytics-app-store/iter2-verify/`.
- Walked over the API: Connect twice and approve, the way back inside the
  platform's 5 s floor, a non-administrator's Install, Update and Try again,
  a restored database on every screen, Ideas with the platform paused, Sign
  In twice and the way back. In the browser: Settings connected (red
  Disconnect row), Disconnect and its confirmation, Find More Apps not
  connected, Connect, approve, back on Find More Apps, Ideas not connected,
  an unapproved way back.
- Hurried (a fresh agent, screen only, `i2verify/hurried/`): connect to
  search more apps, confusion 1; disconnect and reconnect, confusion 3.
- No revert. Open: the workspace name (platform), the old key after
  Disconnect (platform), Find More Apps still waits 20 s for a platform that
  does not answer, a GitHub 5xx read as a missing version, "Signed In" after
  Connect.

## API walk 2026-12-16 (improve iteration 3, 19.0.1.17.0, analysis only)

- Suite: `tools/ci_test.sh` on `odoo:19.0`, 0 failed, 0 errors of 325 tests
  (tours skip).
- Stack: this branch alone in `odoo:19.0` (port 8169), odoo-mcp-pro-admin
  running locally (dev login, its own Postgres, an introspection stand-in,
  the workspace set to an active subscription with a Pro seat by SQL for
  Ideas), and a stand-in at the HTTP boundary in front of it that forwards,
  waits 25 s, answers 502 HTML, 302 elsewhere, or 200 with a web page. A
  revoke during the day is `app_installations.revoked_at` set by SQL. Calls
  are JSON-RPC as the web client sends them; the approval pages are walked
  with a dev-login session.
- Not run: an Odoo we host (no hosting agent), real GitHub downloads (TLS
  interception here, so a GitHub 5xx still reading as "does not have this
  version" is from the code only), Mail Pro beside pan_apps, Odoo 18 and 20,
  the browser.

## Verification of iteration 3 (2026-12-16, 19.0.1.18.0)

- Suite: `tools/ci_test.sh` on `odoo:19.0`, 0 failed, 0 errors of 341 tests
  (tours skip). The same suite with this iteration's models and controllers
  put back to de6a33a: 11 failed, 6 errors; 15 of the 16 new tests in
  `test_seams.py` fail without their fix (the 16th, an expired approval, is
  the guard that stays green). ruff check and format pass; version bump
  19.0.1.15.0 -> 19.0.1.18.0 against origin/main. `--mode=upgrade` not run.
- Stack: this branch alone in `odoo:19.0` (port 8169), odoo-mcp-pro-admin
  running locally (dev login, its own Postgres, an introspection stand-in)
  behind a stand-in at the HTTP boundary (forward, 25 s, 502 HTML, 302, 200
  web page). Revoke by SQL on `app_installations.revoked_at`; an idea at the
  platform by SQL on `app_ideas`. Walks: scratchpad `v3it/v1_pairing.txt`,
  `v3it/v2_answers.txt`. Playwright at 1440 and 390 px, screenshots in
  `shots/odoo-pantalytics-app-store/iter3-verify/`. Hurried: a fresh agent,
  screen only, `v3it/hurried/report.txt`.
- No revert. Open: a pairing poll the platform answers after pan_apps gave
  up loses the approval (platform), the install hint over an empty result,
  "Signed In" after Connect, a list/cards switch on Ideas at desktop width,
  `useExternalListener` to check on the 20.0 port.

## Stable pass 2026-12-16 (19.0.1.19.0)

- Fixed, each with a test that fails without it: Disconnect calls
  `link/end` (a failure still disconnects here and says so after the
  reload); after Connect the line says Connected with the workspace, not
  Signed In; the install hint only above results. The workspace name from
  pan_apps' own answer needed no change here (platform 7415257), now pinned
  by a test.
- Not changed: the approval lost when the platform answers after 20 s is
  the platform's single-shot `collect_key` (handoff).
- Suite: `tools/ci_test.sh` 0 failed, 0 errors of 351 tests; `--mode=upgrade`
  (origin/19.0 at 19.0.1.15.0, then `-u`) 0 failed of 351. ruff and the
  version bump (19.0.1.18.0 -> 19.0.1.19.0) pass. Walk: this branch alone in
  `odoo:19.0` on 8169, odoo-mcp-pro-admin on 8010 (dev login, user2), a
  stand-in proxy for the 502 case; screenshots in
  `shots/odoo-pantalytics-app-store/stable/`.

- **Shorter texts (19.0.1.24.0).** Every sentence on a pan_apps screen went
  back to standard Odoo words; the sentences quoted in the rows above are the
  ones of the version named there. Tests: the whole module suite, with the new
  sentences. A refusal stored in `last_error` before this version
  (`not_hosted`) is still recognised by the next sync.
