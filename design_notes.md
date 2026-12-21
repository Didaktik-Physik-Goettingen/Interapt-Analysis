# Design notes — Analysis of the learning modules' data

How the data gets from the server to an analysis, and why it is done this way: for anyone (or any Claude session) who runs or extends it. **How to** set it up and run it is in `README.md`. The data is collected by the portal's API (`../interapt-portal/`: `api/schema.sql` is the schema, section 4 of its `design_notes.md` explains the tables) and by the LimeSurvey surveys that run beside the course (draft: `../Other/LimeSurvey/`; dates: `../Other/INTERAPT_dates.md`).


## 1 Status (2026-12-17)

The pull from the database works (`pull.py` here, `api/export.php` in the portal; on the server since 2026-12-12). The surveys are exported by hand and put into their folder. `helpers/load.py` reads both into pandas with proper types (section 3). A dashboard shows the survey's answers as group numbers. Matching responses to accounts is left for later. The processed and analysis stages are not built yet. The t1 surveys started on 2026-12-14.


## 2 Decisions

### Decided (Carlo, 2026-12-12)

| Decision | Why |
|---|---|
| **Data is pulled straight from the web, at any time, as often as needed** | Not one export at the end: preliminary results during the semester, and the pipeline is tuned on them. For the database; LimeSurvey offers no way, its exports are made by hand (below). |
| **Python and pandas from the pull onwards** | |
| **Only scripts are shared; everyone who runs the analysis pulls the data themselves** | Nothing sensitive is passed around. Jasper will probably analyse the data too; how is still open. |
| **No SSH** | GWDG: „Zugang per SSH ist aus Sicherheitsgründen nicht möglich.“ So no tunnel to the database and no `mysqldump` on the server. |
| **The database is read through an export endpoint in the portal** (`GET /api/export`), not by a direct MySQL connection | Works over HTTPS without SSH. Even if the database accepted connections from outside, everyone analysing would need its credentials; the endpoint can only read, and each person gets their own key, which can be withdrawn alone. |
| **Usernames never leave the server** | Students choose them freely (even `@` is allowed), so one can be a real name. The export has `user_id`, `cohort` and `codename` instead. To be reconsidered only if the survey asks for the username (section 5). |
| **Each person's key is made on their own computer**; the server gets only its hash | The key is never sent to anyone, and one access can be withdrawn alone. |
| **Every pull is a full one, into a dated folder** | The data is small. A student deleted on the server is missing from the next pull without further work. A folder appears only once the pull is complete. |
| **The data lies in this directory, in `interapt-data/`** (Carlo, 2026-12-12) | Scripts and data in one place. As the directory is also the git repository that gets shared, `interapt-data/` is in `.gitignore`, and `pull.py` refuses to write where git wouldn't ignore it. The key stays outside, in `~/.config/interapt/config.toml`. |
| **Notebooks are committed without their outputs** (`nbstripout`, `.gitattributes`) | Outputs can show students' rows. The filter has to be installed once per clone; without it git commits the outputs. |
| **No generator for synthetic data** | The database holds only made-up data so far (Carlo, 2026-12-12), which serves for building and testing. That ends with the first students: the consent text rules out passing data to third parties, so from then on Claude sessions don't read pulled rows. |

| **`raw/` has one folder per source: `database/` and `limesurvey/`** (Carlo, 2026-12-15) | The pulls pile up; in one folder they hid the surveys. |
| **Survey folders are named `<label>_<survey id>`, e.g. `t1_925571`** (Carlo, 2026-12-15) | The id alone doesn't say which time of measurement it is. The folder name is the only place the label is kept, so `load_survey("t1")` works; a new survey (t2) needs only its folder. |
| **The archive is put into its folder by hand; no filing script** (Carlo, 2026-12-17) | Simpler. The file can keep its download name: `helpers/load.py` takes the newest archive by the time LimeSurvey made it (stored in the zip), and refuses an archive whose survey id isn't the folder's. Older archives may stay or be deleted. |
| **Dashboard: a local Streamlit app, group numbers only** (Carlo, 2026-12-15) | To see how each question was answered while the survey runs. Local, as every copy of the data is; not hosted anywhere (the consent text). n, mean, SD and counts per option (a mean hides answers piled at one end); no free text, no code, no single response. **Small groups are shown too** (Carlo, 2026-12-15): a minimum of 5 would hide the Lernmodul almost always, since few students use it; the n stands beside every number instead, and with n = 1 a „mean“ is one person's answer. Streamlit's usage statistics are off (`.streamlit/config.toml`). |
| **Matching survey responses to accounts: postponed** (Carlo, 2026-12-17) | Built on 2026-12-15 (the script proposed accounts by code with evidence, a person decided) and removed again to keep things simple; it is in git history (commit a0989d9: `matching.py`, `matching_app.py`). The code is the only link and isn't unique, and the birthplace was missing from the first responses. |
| **LimeSurvey: exported by hand, as survey archive (`.lsa`)** (2026-12-15) | There is no way to pull it (the RemoteControl API isn't available). Of the formats offered (JSON, CSV, R, `.lsa`), the archive is the only one with the structure in it: the answers are named by LimeSurvey's ids, which the structure turns into the question codes, so neither a changed question text nor an export setting changes a column. The JSON export, for one, names columns by the full question text. It also holds the time spent per page. |
| **Both of LimeSurvey's column namings are read** (2026-12-21) | The server went to LimeSurvey 7 between the exports of 2026-12-17 and 2026-12-21, which renamed the answer columns (`925571X107056X1051178` → `Q1051178`, subquestions `Q…_S…`, other `Q…_Cother`, a ranking as one JSON list) and the timings (`G…time`, `Q…time`). `helpers/load.py` took the new columns for unknown ones, so every question was empty and every score NaN. It now uses whichever name the archive has, splits the ranking into its old per-rank columns, and warns when a column fits nothing in the structure. Comments, dual scales and text arrays aren't in t1; their new names follow LimeSurvey's manual, untested. |
| **Mock and test accounts are dropped when loading** (Carlo, 2026-12-18) | `load_pull(exclude_users=[…])` removes them from every table, so no later step can bring them back. The list is `EXCLUDE_USERS` in the notebook's first cell; so far user 8. |
| **ICAP from the module logs: behaviour mapped to modes, scored per unit, a profile first** (Carlo, 2026-12-18) | Few Lernmodul students answer the survey; the logs cover all who used the module. Passive: read only. Active: „Wichtig“ marks, glossary lookups (≥ 2 s, not the list), time in a Pohl simulation (≥ 30 s; precession's and diffusion's simulations sit inside the pages and gate „Weiter“, so everyone uses them). Constructive: learning questions answered (voluntary in all three modules), retried after a wrong answer until correct, „Unklar“ marks resolved. Interactive isn't visible. A unit is a sub-page of a learning route or of a Pohl simulation page (2026-12-18: per route, with 1–2 routes per student, nearly every score was 1 or 6; a route has 3–8 sub-pages), worked on from 15 s (visits capped at 30 min) or with any evidence; marks carry their sub-page, answers and glossary views are placed on the sub-page open at that moment (checked: agrees with the recorded sub-page for 15 of 16 marks); tests, decisions, guides and the start page don't count. Per student and module the share of sub-pages with A and with neither (P), and of the sub-pages offering a question the share with C (else a student's maximum would depend on the pages visited), so that the amount worked through doesn't count as engagement; put on 1–6 (Carlo, 2026-12-18: only the survey's range, not agreement). Overall score (2026-12-18): each sub-page by its highest mode (P = 1, A = 2, C = 3), averaged, on 1–6. **No in-between modes** (2026-12-18): the poor separation of the first data comes from 1–2 units per student (a share can then only be 0, ½ or 1) and from questions answered in almost every unit; finer steps within ICAP's four modes would have no basis. Separation comes from more units per student and from signs that vary; `prevalence()` shows which do. Not comparable with the Praktikumsbuch (no logs) nor on one axis with the survey's ICAP; compare within a module. `helpers/engagement.py`. |
| **Code in modules in `helpers/`, results in the notebook** (2026-12-18; folder: Carlo) | `analysis.ipynb` only calls functions (e.g. `helpers/scales.py`) and shows what they return. What one runs (`pull.py`, `dashboard.py`, the notebook) stays at the top, everything imported is in `helpers/`. So the computing code is versioned and reviewed as code, and two people's notebooks can't drift apart in it; the notebook stays short. `%autoreload 2` picks up a changed module without restarting the kernel. |


## 3 The pipeline

| Stage | Content | Rule |
|---|---|---|
| **Raw** | one folder per pull: the database's tables, the survey answers, a manifest (time of the pull, rows per table) | never edited |
| **Processed** | one tidy table per kind of event (visits, attempts, ratings, marks, glossary), the students, the survey answers (one row per answer) | nothing is interpreted: odd rows are flagged, not dropped |
| **Analysis** | summary tables, above all one row per student × module × unit; built in notebooks or small functions | rebuilt at any time |

What counts as relevant is not known yet. So every choice that depends on the question (idle cut-offs, misclicks, scores) belongs in the last stage, where it can change without a new pull.

Lookup tables, kept with the scripts:
- **Units.** The same unit has different names: a visit has `/learning/e2-damped-oscillations` or `/test/test-e-damped`, an attempt `e2-damped-oscillations-module` or `e-damped-oscillations-test`, a rating `e2-damped-oscillations`. Two ratings cover two routes: `t2-free-oscillations` (T1 and T2) and `p3-pendulum` (p2 and p3).
- **Survey items.** Construct, scale (0–5, 1–6, 0–10 and 0–4 all occur), reversed or not, and the counterpart: most batteries exist twice, for the Lernmodul and for the Praktikumsbuch (`PB…`).

**The surveys** (`load_survey()`): one row per response with the answers under their question codes (a subquestion as `KIM_KIM1`), `complete` (submitted), the seconds per page (`time_p01` …), and the personal code built as the login page builds it: `codename` (all five characters) and `codename_prefix` (the first four, without the birthplace). Scales are numbers (also `AO01` … `AO10`, by their labels); a question not shown is missing, an unticked box shown is `False`. LimeSurvey's times are German local time, converted to UTC. The codebook has, per column, the page, the type, the texts, the condition under which it was shown and the answer labels. Which items are reversed isn't in LimeSurvey: that list is still to be made (section 5).

**Comparing results between people:** pulls made at different times differ. `received_at` is the server's clock, so a common cut-off on it gives everyone the same rows, apart from students deleted in between.


## 4 What the data can and can't say

- **Matching** survey and module data works only through the code (e.g. `MA07G`), the module and the date. Codes aren't unique; a shared code, and one student with two accounts, look the same. Such cases are flagged, not guessed.
- **Page times include time in a hidden tab** (`analytics.ts` ends a visit only on navigation or `pagehide`). Glossary times don't. Long visits need a cut-off in the analysis.
- **Pairs and guests:** who worked on the partner's account or as a guest has no module data and looks like someone who didn't use the module.
- **Dev mode and test accounts aren't marked** in the database.
- **The choice of guide (E1, T2, …) isn't logged**; the survey asks for it (`Variante`).
- **The modules change during the semester.** Each attempt stores its question's text, so changed questions can be found; changed page texts can't, except through the modules' git history.
- **No causal claim from Lernmodul vs. Praktikumsbuch:** the students choose, and the survey draft has no knowledge test, only self-reports.
- **Interim results** are for the pipeline and for finding data problems. The main comparisons should be written down before looking at them.


## 5 Open items

- **The birthplace isn't asked (found 2026-12-15):** in survey 925571 the question `CodeC` has the condition `0`, so it is never shown, and it isn't mandatory. The ten responses until 2026-12-15 have no birthplace, so their code has four characters (`codename_prefix`), which matches more accounts than the full code. Set the condition to `1` and make it mandatory.
- **Scale scores (`helpers/scales.py`, 2026-12-17; to be confirmed by Carlo):** one score per person and scale, the mean of the answered items (at least half), on the side named in `Lernmodul`; Lernmodul vs. Praktikumsbuch with Welch's t, Mann-Whitney U and Hedges' g. Defaults set by Claude, all in `SCALES`: Rehfeldt = Lernertrag and Unterstützung together (14 items, none reversed); **items switched off in the survey are left out** (2026-12-21; codebook column `off`): in t1 the pages „Unterstützung durch Lernmodul/Praktikumsbuch“ and „Ein paar Fragen zu Ihrer Person“ have the condition 0, and KIM10–12 too, so Rehfeldt is Lernertrag only (4 items) and KIM has 9 items, none reversed; deliberate, or to be switched on for t2? ICAP = the five basic items, higher = more engaged, SQ001 (no notes, passive) reversed, the two interactive items left out (shown only to those who worked with others); CogLoad = load, SQ007–010 (understanding improved, germane) reversed; KIM = intrinsic motivation, KIM10–12 (pressure) reversed. CogLoad (intrinsic, extraneous, germane) and ICAP (passive … interactive) are by design not one dimension each; their subscales may be the better unit. Figure: a box plot per group with every person as a point (Carlo, 2026-12-18). `usability_SQ002` is reversed too, but not part of these four.
- **The t2 survey** will be a survey of its own (925571 is „vor der Versuchsdurchführung“): its archives go into `limesurvey/t2_<its id>/`.
- **ICAP single score and validation:** after looking at the profiles, choose a single score (e.g. the mean highest mode per unit, P = 1 … C = 3). Once responses are matched to accounts, check survey items against logs: SQ002 (marked) against „Wichtig“ marks, SQ001 (read without notes) against units with passive only. The learning questions could be tagged recall or reasoning, since only the latter are clearly constructive.
- **Matching responses to accounts** (postponed, section 2): by hand, with the code, module and date as evidence. Whoever matches keeps the decisions in their data folder; if both Carlo and Jasper match, one file has to be agreed on (it links responses to accounts, so it is data, not a script).
- **Export on the server:** deploy the portal, add `export_keys` to the server's `api/config.php`, first pull. A pull made before the first students can be kept as test data.
- **Consent and storage:** the consent text (`../interapt-portal/login/index.html`) promises processing „ausschließlich auf der sicheren IT-Infrastruktur der Universität Göttingen und der GWDG“. Everyone who pulls has their own copy, so this holds for each of their machines. To be confirmed with the data protection officer, who still has to agree to the text anyway.
- **Withdrawals** must reach the local copies: delete older pulls on every machine and pull again. The survey answers have to be deleted in LimeSurvey separately.
- **Sharing other than through git** (a zip, a synced folder) would include `interapt-data/` and notebook outputs.
- **Survey questions worth adding, if still possible:** whose account was used (own, partner's, guest), and the module username (optional).
- **Test accounts:** a course key of their own (cohort `test`) would mark them without any code.
- **Hidden tabs:** ending a visit when the tab is hidden and starting a new one on return would fix the page times without a schema change (in the modules).
- **The t2 survey** (after the protocols) isn't drafted here yet; its dates are open.
