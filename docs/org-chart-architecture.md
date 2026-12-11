# Organisation chart — architecture

Read of `Organisation Structure-Mines dtd 08.12.2026.pptx`, 13 slides, against
what the platform already holds. Written before any code, because three
decisions here change what gets built and none of them is mine to take.

---

## 1. What the deck actually is

Ten departments, one slide each, under a single head.

| Slide | Department | Boxes |
|---|---|---|
| 2 | Departmental Heads | 11 people, 2 vacant |
| 3 | Mining Operation | 18 |
| 4 | Environment, Ecology & Sustainability | 11 |
| 5 | ER Mines (HR) | 4 named, 5 vacant, 1 trainee block |
| 6 | Automobile / HEMM | 16 |
| 7 | Civil & Road Management | 2 named, 3 vacant |
| 8 | Business Excellence | 1 named, 2 vacant |
| 9 | PPIC, Geology & Despatch | 16 |
| 10 | SCM & Store | 4 |
| 11 | IT & Digitalization | 4 |
| 12 | Underground Mines | 1 named, 1 vacant head |

Its own legend names three kinds of box: **HOD**, **Reportee**, **Vacant**.

---

## 2. The finding that decides the model

**The chart is of POSTS, not of people.** Four things in the deck make an
employee-to-manager table unable to hold it:

**Posts exist with nobody in them.** "Head Mining Operation", "Head Underground
Mines", "Vacant Doctor", "Vacant IR, PR, Admin", "VACANT MPICC", "VACANT Cost
Accountant", "Vacant Geotechnical Engineer". A vacancy has no employee id, so
it cannot be a row keyed on one — and the vacancies are the half of this chart
an HR head actually works from.

**One person holds two posts.** A Vijay Satyam is Safety Manager under Mining
Operation (slide 3) and Manager Mining Ops under Underground Mines (slide 12).
A single `manager_empid` on an employee cannot say that.

**Some boxes are not posts at all.** "Tyre Management", "Crawling Equipment
Management", "General Management", "Despatch", "Geology & Surveyor", "Costing
& MIS" are groupings that organise the boxes under them. Stored as people they
become phantom employees; dropped, the chart loses its shape.

**One box is a number.** "14 DETs — under training till 31 January 2027" is a
headcount with an expiry date, not a person and not a post.

---

## 3. Three vocabularies for the word "department"

This is the problem that outlives the chart, and the HR module will trip on it
whatever we build.

| Source | Count | What it is |
|---|---|---|
| HR master (`v_employee_master.department`) | **67** | payroll / cost-centre classification |
| `org_unit` table | **31** active | what Equipment 360 tags machines with |
| This deck | **10** | the operational reporting structure |

**Only 19 names are shared between the HR master and `org_unit`.** The deck's
departments mostly do not exist in `org_unit` at all — no Business Excellence,
no PPIC, no SCM, no Underground.

And they genuinely disagree rather than merely differ in spelling. Everyone the
deck places under **Automobile/HEMM** sits, in HR's data, under COB PLANT,
ELECTRICAL, MECHANICAL, AUTOMOBILE and ENVIRONMENT MONITERING. Everyone under
**PPIC, Geology & Despatch** sits under STORE, QC & DESPATCH, PPIC, GEOLOGY,
MINING OPERATIONS, SUPPLY CHAIN MANAGEMENT and WEIGH BRIDGE.

Neither is wrong. Amarendra Sarangi really is costed to COB PLANT and really
does head Engineering & Dev Project. **They are two different true facts, and
the mistake would be to pick one and overwrite the other.**

So: keep both, map between them, and never let a screen say "department"
without saying which kind it means.

---

## 4. How well the deck resolves to real employees

Matched by word, then by similarity — the same rule the people search uses.

**71 of 88 names resolved. 17 did not.** The misses fall into three kinds, and
only one of them is a data problem:

**Initials instead of a name (fixable).** "BRK Padhi" — Chief Mines, the top of
the entire chart — matches nothing, because the master holds BISWARANJAN KUMAR
PADHI. The deck writes the initials; the master writes the name.

**Spelling (fixable).** "Siraj Ahmed" is SIRAJ AHMAD. "Akash Yadav" is held in
the master as literally **`AKASH .`** — a dot where the surname should be.

**Genuinely not in the employee master (not a data problem).** A Vijay Satyam,
Ashok Kumar Gadhai, Pramod Ash, Swastik Roy Chowdhry. The deck itself flags
some of this — "T.K. Sarkar AGM(Retainer)", "Anupam Behera Consultant" — so
retainers, consultants and contractors appear on the chart but not on the
payroll master.

**The chart must therefore allow a box with no employee behind it** — not only
for vacancies but for people who really do work here and really are not in
`v_employee_master`.

**And matching must never be silent.** "Akash R Das" fuzzy-matched to PRAKASH
DASH, a different person; "K K Sahu" returned four candidates. A chart that
quietly picks the top-scoring row will put the wrong face next to a name and
nothing will ever say so. Every link wants to be confirmed by a human once, and
to record that it was.

---

## 5. Correction — most of this already exists

**Written before I looked at the Organisation section. That was my mistake,
and it is worth leaving the error visible rather than quietly rewriting it:
the model I proposed below is, in nearly every particular, already built.**

| I proposed | Already in the platform |
|---|---|
| `org_node` | **`org_post`** — 30 rows, with `reports_to_post_id`, `post_type`, `status` |
| `org_node_holder` | **`org_post_holding`** — 23 rows, with `valid_from` / `valid_to`, `basis`, `source`, **and `confirmed_by` / `confirmed_at`** |
| `org_unit_alias` | **`org_unit_source`** — 30 rows, keyed by `system` (`SAP_DEPT` …) |
| — | **`org_accountability`** — 15 rows, the "what each holds" tab |

The confirm step I argued for in section 4 — every link checked by a human
once, and recorded — is already there and already being used: **23 holdings
proposed, 0 confirmed.**

So this is not a schema to build. It is a schema to FILL.

### Which is the real reason the map looked empty

The structure on file is **two levels deep**: one site, and 29 departments
hanging straight off it. Every post is `DEPARTMENT_HEAD` (29) or `SITE_HEAD`
(1). There is no third level, because nothing below a department head has ever
been entered.

The deck has five levels and roughly a hundred posts.

A map drawn from today's data is a wide, shallow fan — correct, and nearly
useless. That is not a drawing problem to solve with a better layout; it is
the drawing telling the truth about the data.

**And two faults the list was hiding:**

* **Effluent Treatment Plant is a second root.** It is parented to nothing, so
  it is not under Sukinda Mines at all. In a list that is invisible. On a map
  it floats beside the site, which is what it actually is.
* **8 of 31 departments have no head recorded**, and the other 23 are proposed
  by a rule rather than confirmed by a person.

### So the work is loading, not modelling

1. Deepen `org_unit` where the deck shows sub-units
2. Create the posts the deck names, below the department heads
3. Attach the 71 resolved people as holdings, leaving them PROPOSED
4. Raise the 17 vacancies against their posts
5. Fix ETP's parent
6. Then have somebody confirm — which is the step that turns all of it real

Everything below was written before I knew the above. The vacancy model in 5a
still stands: there is no vacancy table, and `org_post` with no holding is the
closest thing, which records that a post is empty but not since when, why, or
what is being done about it.

---

## 5b. The model as originally proposed (superseded by 5 above)

Five tables. Versioned, because the deck is dated and HR will reissue it.

**`org_chart`** — one row per edition. `source` ("PPTX 08.12.2026"),
`effective_from`, `published_by`, `is_current`. Keeping editions is what lets
the chart answer "who ran Mining Operation in December" a year from now, and
what makes replacing it safe: a new edition does not destroy the old one.

**`org_node`** — one row per box.
`node_id`, `chart_id`, `parent_node_id`, `kind`, `title`, `subtitle`,
`org_unit_id` (nullable), `sort_order`.
`kind` is `POST` | `GROUP` | `NOTE` — the three things the deck actually draws.
`parent_node_id` carries the hierarchy, so a vacant post still holds its place
and still has children.

**`org_node_holder`** — who is in a post, and when.
`node_id`, `emp_id` (nullable), `person_name`, `from_date`, `to_date`,
`match_confidence`, `confirmed_by`, `confirmed_at`.
Nullable `emp_id` plus a plain `person_name` is what lets a retainer or a
consultant appear. A post with no current holder row is vacant, which is a
state the chart shows rather than a gap it hides. Two rows for one person in
two posts is simply two rows.

**`org_unit_alias`** — the mapping in section 3.
`org_unit_id`, `alias`, `source` (`HR_MASTER` | `DECK` | `SAP`).
One row per name any system uses for a unit. This is what stops a fourth
vocabulary appearing the next time somebody needs a department list.

Nothing here replaces `manager_empid`. That stays what it is — HR's record of
who signs whose leave — and the chart stays what it is: how the mine is run.
Where they disagree, both are shown, because the disagreement is information.

---

## 5a. Vacancies are the point, not a gap

A post with nobody in it is the thing an HR head works from, so it gets to be
a record you can act on rather than an empty space on a picture.

### What the deck already gives us

**17 distinct vacancies.** Not 14, which is how many boxes mention one, and
not 25, which is what a naive import produces.

Slide 2 carries a summary list of twelve open roles for the whole mine, and
the department slides name thirteen more. **Seven appear on both** — Civil
Engineer, Cost Accountant, Geotechnical Engineer, Hydrogeologist, Industrial
Engineer, MPICC and the Mining Operation head. An importer that reads every
slide and trusts what it finds will create each of those twice, and the
duplicate will look exactly as real as the original.

**That summary list is also the key to an ambiguity nothing else resolves.**
Three boxes in the Automobile column — "Tyre Management", "Crawling Equipment
Management", "General Management" — carry a function and no person. Read on
their own they look like section headings, exactly like "Despatch" and
"Costing & MIS" elsewhere. They appear in slide 2's vacancy list, which is the
only thing in the whole deck that says they are **unfilled posts**. Any
importer that skips slide 2 as "just a summary" gets those three wrong, and
gets them wrong silently.

### The model

**`org_vacancy`** — one row per unfilled post, hanging off the node.

`vacancy_id`, `node_id`, `status`, `reason`, `vacant_since`, `target_fill_date`,
`priority`, `headcount`, `notes`, `raised_by`, `updated_at`.

`status`: `OPEN` | `IN_RECRUITMENT` | `OFFER_MADE` | `ON_HOLD` | `FILLED` |
`DROPPED`. A vacancy that is filled or dropped is closed, not deleted — how
long a post stood open, and whether it was ever really needed, is the only
evidence next year's sanctioned-strength argument will have.

`reason`: `NEW_POST` | `RESIGNATION` | `RETIREMENT` | `TRANSFER` |
`DEATH_IN_SERVICE` | `SANCTIONED_NOT_FILLED`. It decides urgency more than
grade does — a resignation leaves work nobody is doing today; a new post is
capacity somebody has argued for.

`headcount` because the deck already needs it: "Vacant 1 — Executive
Timekeeper" is a count, and "14 DETs under training till 31 January 2027" is
the same idea from the other side.

**Adding a vacancy creates the post.** The two are one action, not two —
otherwise somebody raises a requirement for a post that is not on the chart,
and the chart and the hiring plan drift apart within a month. So "add a
vacancy" writes an `org_node` of kind `POST` with no holder, and an
`org_vacancy` against it.

### What makes it worth maintaining

**Ageing is the number.** "Vacant" is a state nobody acts on; **"vacant 94
days"** is an argument. `vacant_since` is the only field here that makes the
list uncomfortable to look at, which is precisely its job. For the seventeen
we already have, that date is unknown — the deck does not say — so it starts
as the deck's own date, 08-12-2026, and is marked as an assumption rather than
quietly presented as fact.

**Vacancy against structure, not in a list of its own.** A vacancies page
becomes a page nobody opens. The same seventeen rows seen on the chart — a
department whose head is a dashed empty box — are an argument that makes
itself. Count per department on the department box; the empty posts drawn in
place, where the hole in the structure is visible.

**It should disagree with HR out loud.** A post marked vacant whose holder is
still on the payroll, or a filled post whose holder has left, is worth
surfacing rather than resolving quietly. That disagreement is usually the
chart being out of date, and it is the only thing that will ever say so.

### Two more I would add, if you want them

**Sanctioned strength per node** — `sanctioned` beside `headcount`, so the
chart can say "3 sanctioned, 2 in post, 1 vacant" rather than only showing
what exists. It is the shape every manpower argument takes, and without it a
department that is short by design looks the same as one that is short by
accident.

**A note of what the post is for.** One line, written when the vacancy is
raised. Six months later, nobody remembers why "Process Control Manager" was
opened, and a vacancy nobody can justify is the one that gets cut — sometimes
rightly, sometimes not, and with no way to tell which.

---

## 6. What I need decided

**0. Confirm the correction above is how you want to proceed** — fill the
existing tables rather than build new ones. I am confident it is right, but I
got this wrong once already today by not looking first.

**1. Is the deck the authority, or HR's data?** I propose the deck for the
*mines* chart — it is current, it is signed off, and it holds vacancies HR's
data cannot express. HR's `manager_empid` stays as a second opinion the chart
can be checked against. Say if you want it the other way round.

**2. Who maintains it after the first load?** A chart typed in once and never
updated becomes a confident lie in about two months, which is worse than the
PowerPoint because nobody distrusts a screen. Either HR edits it on the
platform, or we re-import each new deck and accept that it is only as fresh as
the last file. **I would build the importer either way, and the editor only if
somebody is named to use it.**

**3. Do the 17 unmatched names get resolved now?** Four are genuinely not
employees and need no fix. The rest need somebody who knows these people to
confirm them — ten minutes of a person's time, once, and then the chart is
real. I can produce the list ready to tick.

**4. Does a vacancy need an approval step before it counts?** Right now anybody
who can edit the chart could open a post. If a vacancy is going to be the thing
recruitment works from, it probably needs somebody's sign-off to become real —
`raised_by` and a `approved_by` / `approved_at` pair, and a status of
`PROPOSED` ahead of `OPEN`. I have left that out of the model above because it
is a process question, not a schema one, and guessing at somebody's approval
chain is how a field ends up never being filled in. Say the word and it is two
columns.

---

## 7. Order of work

1. Migration for the five tables, with the deck's structure as the first chart
   and its seventeen vacancies as the first open requirements
2. Importer that reads a .pptx and produces an edition — so the next deck is a
   file, not a retyping job. It must read slide 2's summary list, which is
   what disambiguates an unfilled post from a section heading, and it must
   dedupe against the department slides or it will create seven vacancies twice
3. Add / edit / close a vacancy, since that is the part HR will actually use
4. The 17 unmatched names put to somebody to confirm
5. Then the presentation view

Built in that order, the chart is correct before it is beautiful. The other
order produces a handsome diagram of the wrong structure, which is harder to
argue with.
