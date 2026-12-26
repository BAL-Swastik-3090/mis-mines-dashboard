/**
 * Which pages this person may open — decided once.
 *
 * There were two answers to this before, one in the sidebar and one in the
 * route guard, and they disagreed. Both read `allowed_pages` and both treated
 * an empty list as "show everything", which was written as tolerance for an
 * older session payload that did not carry the field.
 *
 * That is fine while everyone has at least one dashboard, and wrong the moment
 * somebody does not. An operator registrar holds four permissions, none of them
 * `dashboard.*`, so the server correctly sent `allowed_pages: []` — and the
 * sidebar read the empty list as "no restriction" and drew every dashboard tab.
 * The API refused the data behind each one, so the screens loaded and then
 * filled with 403s: the platform looked broken rather than closed.
 *
 * Absent and empty are now different things. A payload without the field is an
 * old session and still sees everything; a payload with an empty list is a
 * person with no dashboards, and sees none.
 *
 * TWO KINDS OF PAGE. The five dashboards are granted through the page matrix
 * and arrive as `allowed_pages`. The platform screens — MineHub, Shift Control,
 * Workforce, Access Control — are deliberately outside that matrix and gated on
 * the permission each one needs, because the screen that grants access must not
 * be something you can revoke from yourself. Both kinds are resolved here, so
 * "can I open this" has one answer.
 */
import type { AppPage } from "./useAppPage";

/**
 * Pages open to anyone signed in.
 *
 * A THIRD kind, alongside the dashboards (granted by `allowed_pages`) and the
 * platform screens (granted by permission). Weather reads no protected API at
 * all — Windy and Open-Meteo are both fetched by the browser directly — so
 * there is nothing behind it to protect. Gating it on a `dashboard.*`
 * permission would mean inventing a permission, seeding it against every role
 * in the database, and still guarding nothing; and whoever was missed would
 * simply lose the forecast for no reason.
 */
const OPEN_PAGES: ReadonlySet<AppPage> = new Set<AppPage>([
  "weather",
  // DATA HEALTH USED TO BE HERE, and the note said it was open "for the same
  // reason the banners are" -- a staleness warning withheld from the person
  // acting on the figure is not a warning. The argument is sound; the banners
  // it rests on were never built. useSectionHealth() below is exported and has
  // no callers, so the openness bought an assurance nobody receives.
  //
  // It is now a permission, in PAGE_PERMISSION (migration 210). If the
  // per-section banners are built later, they need the figure without needing
  // the page -- a second, narrower endpoint, not this one reopened.
]);

/** What each platform screen needs. The dashboards are not here — they come
 *  from the server as allowed_pages.
 *
 *  A page listing more than one permission opens with any of them. MineHub
 *  holds two registers that are different jobs: machines for the equipment
 *  registrar, people for the operator registrar. Requiring the machine
 *  permission to reach the page meant an operator registrar had to be given
 *  the machine register to do their own work, which is how a permission
 *  becomes meaningless. Each tab inside still states what it needs. */
export const PAGE_PERMISSION: Partial<Record<AppPage, string[]>> = {
  // Procurement carries quotation values, vendor pricing and payment
  // positions. Not every holder of a dashboard login should see those, so
  // the page is gated the same way the endpoints behind it are.
  //
  // TWO CODES, AND THE SECOND IS WHY ANYONE CAN OPEN IT TODAY.
  // mines.prpo.view is the precise one and nobody holds it yet -- it is new,
  // and the map that grants it is maintained in the registry, not here.
  // Listed alone it would ship a page invisible to everybody including the
  // person who has to grant it, and the first thing anyone would do about
  // that is take the check out. link.prpo.view already gates the other
  // team's PR/PO Status link, so the people who may already look at Mines
  // procurement can open this too, which is the right audience on day one.
  // Granting mines.prpo.view later narrows it without touching this file.
  "pr-po": ["mines.prpo.view", "link.prpo.view"],
  // Its OWN permission, not one borrowed from a widely-held entry.
  // link.prpo.view above is held by thirteen of fifteen roles because it
  // was created for an unrelated shortcut; gating a checklist editor that
  // way would let anyone who can sign in change what blocks a machine.
  "hoto-checklists": ["hoto.admin"],
  // Read-only, so a wider audience than the editor: supervisors, workshop,
  // safety and management all have reason to open a handover record.
  "hoto-register": ["hoto.view", "hoto.admin"],
  // Reading a plan needs plan.view; whether the Save button does
  // anything is decided by the server, which returns may_edit.
  "plan-despatch":   ["plan.view", "plan.despatch.edit"],
  "plan-cobp":       ["plan.view", "plan.despatch.edit"],
  "plan-excavation": ["plan.view", "plan.excavation.edit"],
  // The faces are the excavation plan's own vocabulary, so whoever files
  // that plan maintains them.
  "plan-faces":      ["plan.view", "plan.excavation.edit"],

  // The workshop reads this and the workshop acts on it, so the same
  // permission that lets somebody file a handover lets them move a defect
  // along -- the server checks hoto.capture on the transition itself.
  "hoto-defects": ["hoto.view", "hoto.capture", "hoto.admin"],
  // A supervisor reads this and acts on it from the same screen. Whether a
  // particular action is allowed is decided per action on the server -- the
  // override is the one that needs more than hoto.capture.
  "hoto-board": ["hoto.view", "hoto.capture", "hoto.admin"],
  // Approving a device is letting something into the mine's data, so this
  // one is admin only -- unlike every other HOTO screen, which a supervisor
  // needs in order to do the job.
  "hoto-devices": ["hoto.admin"],
  // Printing the cab stickers is setting the fleet up, which is the same
  // job as editing a checklist.
  "hoto-stickers": ["hoto.admin"],
  // Installing the app is for anyone in HOTO; publishing a version is checked
  // per action on the server (hoto.admin).
  "hoto-app": ["hoto.view", "hoto.capture", "hoto.admin"],
  /* ── The Daily Entry Hub ──────────────────────────────────────────────────
     ONE PERMISSION PER FORM, which is the whole point of these being pages.
     The access matrix is keyed on AppPage, so this table IS the answer to
     "which entry screens may I see" -- for the rail, for the strip across the
     top, for the shortcut menu in the header and for the route guard, all
     from the same canOpen().

     EIGHT OF THESE USED TO SAY dashboard.mis. That was the honest first step
     rather than the right answer: it is what services/auth.py enforces on the
     endpoints, so the rail agreed with the API instead of inventing a right
     nobody checked. But dashboard.mis is held by eight roles including
     DASHBOARD_VIEWER and MANAGEMENT -- read-only audiences who were being
     offered eight forms for typing the mine's figures. Migration 137 gives
     each form a view/edit pair of its own and this table now names them.

     A PAGE OPENS ON EITHER CODE. Holding only the .view opens the screen and
     the server refuses the save; holding the .edit implies you may look at
     what you are about to change. Whether the Save button does anything is
     the server's answer, never this file's -- hiding a control is a courtesy,
     the endpoint is the gate. */
  "entry-prev-day":        ["prevday.view", "prevday.edit"],
  "entry-stock":           ["stock.view", "stock.edit"],
  "entry-reserve":         ["reserve.view", "reserve.edit"],
  "entry-rom":             ["rom.view", "rom.edit", "rom.block.edit"],
  "entry-rom-stack":       ["romstack.view", "romstack.edit"],
  "entry-desilting":       ["desilting.view", "desilting.edit"],
  "entry-oee-master":      ["oeemaster.view", "oeemaster.edit"],
  /* BOTH SHIFTING SCREENS SHARE A PAIR, deliberately. They are one job split
     by where the figure comes from -- the day is typed, the month is
     uploaded -- and the two screens read each other's data. Separate codes
     would mean granting two things to let one person do one job. */
  "entry-shifting-actual": ["shifting.view", "shifting.edit"],
  "entry-shifting-plan":   ["shifting.view", "shifting.edit"],
  "entry-dewatering":      ["dewatering.view", "dewatering.edit"],
  "entry-hourly":          ["hourly.view", "hourly.edit"],   // migration 146
  "entry-dsr":             ["dsr.view", "dsr.edit"],         // migration 152
  "entry-cob-analysis":    ["cob.view", "cob.edit"],         // migration 235
  /* NOT an entry permission borrowed from a dashboard, and deliberately not
     dashboard.amira either. Reading what a loss WAS worth is a different
     right from deciding what it IS worth -- the 38 people who may read AMIRA
     are not the people who should be able to reprice it. Migration 143. */
  "entry-fecr-rate":       ["fecrrate.view", "fecrrate.edit"],

  "minehub": ["platform.registry.browse"],
  "manpower": ["platform.operators.view"],
  "operations": ["ops.shift.view"],
  "workforce": ["ops.roster.view"],
  "access-control": ["access.users.view"],
  "market": ["market.view"],
  "organisation": ["org.view"],
  // Reading the month is its own right, not the roster's. The shift
  // in-charge needs to know which machine will be in the workshop
  // tomorrow, and that is not the audience who set the roster.
  "pm-plan": ["pm.view"],
  "weighbridge": ["wb.view"],
  // THE SAME PERMISSION AS THE SCREEN ABOVE IT, deliberately. The two are one
  // section split into what the application recorded and what SAP did; a
  // separate code would have to be invented and seeded against every role
  // before anybody could open the second half of a page they already hold.
  "weighbridge-sap": ["wb.view"],
  // The gate is a different job from the weighbridge and a different
  // person: a security officer admits vehicles, a weighbridge operator
  // weighs loads. Gating the gate on wb.view would mean handing the
  // whole weighbridge to the man on the boundary.
  "gate": ["wb.gate"],
  // Capacity reads the same machines and faces the roster does, and is read
  // by the same people planning the day.
  "capacity": ["ops.roster.view"],
  // Its own permission, because the first version of this was wrong. Gating
  // Usage on access.users.view meant the only way to let a department head
  // read the figures was to hand them the user list and the role grid — a
  // "Usage Viewer" would have been an Access Manager under another name.
  // access.users.view still opens it, so no administrator lost a screen.
  "usage": ["usage.view", "access.users.view"],
  // ITS OWN PERMISSION, as the note here used to say it should be once the
  // mine wanted the two audiences separated. It now does.
  //
  // Riding on dashboard.mis meant all 38 people who may read the MIS dashboard
  // could also read what the contained chromium is worth from mine to plant.
  // That is a narrower thing than production figures, and migration 082 gives
  // it a permission of its own: the superadmins hold it automatically, and it
  // is granted by name to anyone else the mine decides should have it.
  //
  // The sidebar is the convenience; the enforcement is on /api/amira in
  // auth.py, which now maps to this page rather than to mis.
  // THE SAME PERMISSION AS THE OEE SCREEN IT CAME OUT OF. The LCM reads
  // /api/oee/lcm, /api/oee/lcm/by-equipment, /api/oee/lcm/cob and
  // /api/oee/lcm/loss-structure -- all of them
  // already gated on dashboard.oee at the API. Inventing dashboard.lcm would
  // mean seeding a row per role in mines_role_page_access before a single
  // person could open a page they can already reach by scrolling, and
  // whoever was missed would simply lose the matrix.
  //
  // It is listed HERE rather than carried in allowed_pages because the two
  // are resolved differently: allowed_pages names dashboards the server
  // grants, and adding "lcm" to it would need a backend change and a new
  // page key for no gain. The permission is already in the session payload.
  "lcm": ["dashboard.oee"],
  "amira": ["dashboard.amira"],
  // Its own permission (migration 255), superadmin and management only at
  // the mine's request: it states what the company LOST, which is not a
  // production number and does not belong behind dashboard.mis. The
  // enforcement is on /api/moisture-loss in main.py.
  "moisture-loss": ["dashboard.moisture_loss"],
  // Its own permission (migration 150), granted from Access Control: the
  // superadmins and Management by default, anyone else through the "Six Sigma
  // Analysis" role. The enforcement is on /api/six-sigma in main.py.
  "six-sigma": ["dashboard.sixsigma"],
  // Its own permission (migration 210). It was open to anyone signed in, which
  // is how a person granted one entry form still found it in the rail. The
  // superadmins hold it automatically; Management is granted it by the
  // migration; anyone else by name through the "Data Health" role.
  //
  // The rail is the convenience. The enforcement is the /api/data-health rule
  // in main.py -- the endpoint matched no rule at all, so hiding the entry on
  // its own would have left the payload readable to anyone who knew the URL.
  "data-health": ["platform.datahealth.view"],
  // Its own permission (migration 151): it rates each KAM by name, so it is
  // not opened to everyone who types the hourly sheet. Enforced on
  // /api/hourly-mis in main.py.
  "hourly-mis": ["dashboard.hourly"],
  // The executive summary DOES ride on dashboard.mis, and that is right: it
  // shows nothing the MIS dashboard does not already show, only on one screen.
  // Unlike AMIRA there is no narrower audience to separate, so a permission of
  // its own would be a row to seed per role for no gain.
  "executive-summary": ["dashboard.mis"],
  // GATED ON THE REGISTRY, NOT ON dashboard.mis, even though it sits between
  // two pages that use it. The list is .some() -- any one of these opens the
  // page -- so adding dashboard.mis here would not narrow anything, it would
  // show every machine's breakdown reason to everyone who can read the MIS
  // dashboard.
  //
  // registry.VIEW, not registry.browse, by the mine's decision on 10 December
  // 2026. The board shows what the Pre-deployment tab shows, and browse is
  // what that tab asks for -- but availability is read by people who never
  // open the register: the shift viewers and the approvers who need to know
  // what can work today without being able to change a machine's record.
  // view is held by all fifteen who held browse and five more, so this
  // widened the page and took it from nobody.
  "equipment-availability": ["platform.registry.view"],
  // Gated on the MIS dashboard's own permission. Inventing
  // dashboard.product-costing would mean seeding a row per role in
  // mines_role_page_access before a single person could see the screen. The
  // cost sheet reads the same ledger the MIS dashboard does; the plan import
  // lives inside it, so one permission covers both.
  //
  // This was written when AMIRA was gated the same way and said "for the same
  // reason AMIRA is". AMIRA has since been given a permission of its own, just
  // above, because its audience turned out to be narrower. Costing may want
  // the same treatment once the mine decides who should read it -- the figures
  // here are a cost per tonne, which is not obviously something everyone who
  // reads production figures should see.
  "product-costing": ["dashboard.mis"],
};

/**
 * Every page, in the order to offer it.
 *
 * A Record rather than an array, and deliberately: an array lets a page be
 * added to AppPage and to PAGE_PERMISSION without being given a position here,
 * and the result is silent. canOpen() says yes, so the sidebar draws the tab;
 * openablePages() filters this list, so the app concludes the person can open
 * nothing and shows them "No access yet" beside a menu containing the very
 * screen they have permission for.
 *
 * That is exactly what happened to an operator registrar when Manpower was
 * split out. As a Record, TypeScript refuses to compile until a new page has a
 * position, so the omission cannot be made again.
 *
 * Dashboards first because most people have one; the registers next, because
 * the people who have no dashboard are usually there to use one.
 */
const LANDING_RANK: Record<AppPage, number> = {
  // Below Product Costing and beside the external PR/PO Status link it
  // complements: costing says what a tonne cost, this says what is still
  // sitting unordered, unapproved or unpaid behind it.
  "pr-po": 62,
  // Low: whoever administers checklists has a dashboard to land on first,
  // and this is a thing they visit rather than open to.
  "hoto-checklists": 90,
  "hoto-register": 88,
  "plan-despatch": 128,
  "plan-cobp": 129,
  "plan-excavation": 130,
  "plan-faces": 131,
  // Higher than the register: a fitter opening the dashboard wants the
  // queue of what is broken, not the archive of what was handed over.
  "hoto-defects": 86,
  // The highest of the HOTO screens: a supervisor opening the dashboard at
  // the start of a shift wants the board, not the archive or the queue.
  "hoto-board": 84,
  // Below the operational screens: this is set up once and visited when a
  // device is waiting, not every shift.
  "hoto-devices": 88,
  // Next to Devices: both are things done once when the fleet is set up.
  "hoto-stickers": 89,
  // After the stickers: the last thing set up for a new device.
  "hoto-app": 89,
  // Above MIS, where the mine asked for it: the one-screen management view
  // comes before the operational detail it summarises.
  "executive-summary": 5,
  // Between the one-screen management view and the operational dashboard,
  // where the mine asked for it: what can run today, before what it produced.
  "equipment-availability": 7,
  "mis": 10,
  "oee": 20,
  // Directly below OEE, where it was before it had a page of its own.
  "lcm": 25,
  "intelligence": 30,
  // Directly below Intelligence, where the mine asked for it: the dashboards
  // say what happened, AMIRA says what it cost in metal.
  "amira": 32,
  // Between AMIRA and Six Sigma, where the mine asked for it. A fraction
  // rather than a renumbering: this is landing PREFERENCE, the sidebar
  // order is the array in AppSidebar, and shifting two screens that are
  // not part of this change to make room would be a gratuitous diff.
  "moisture-loss": 32.5,
  // Directly below AMIRA Accounting, where it was asked for.
  "six-sigma": 33,
  // Directly below Six Sigma Analysis, where it was asked for.
  "hourly-mis": 34,
  // Sits with the dashboards, right after Intelligence: what the fleet did,
  // then what the ore it produced is worth.
  "market": 35,
  "fuel-management": 40,
  "ev-tracking": 50,
  "product-costing": 55,
  // Before the registers: a machine, a person and a material all have to be
  // held against a department, so the department is the thing to see first.
  "organisation": 55,
  "minehub": 60,
  // Between the machines and the people. It is about both — what the fleet
  // can move depends on the buckets in Equipment 360 and the crews in
  // Manpower — so it belongs where somebody would look for it.
  "capacity": 62,
  // Immediately after Capacity, because they answer two halves of one
  // question: what the fleet could move, and which of it will be in the
  // workshop when you ask.
  "pm-plan": 63,
  "manpower": 65,
  // With the operational screens, not the registers: the weighbridge is
  // run all shift by the person sitting at it.
  "gate": 66,
  "weighbridge": 68,
  // Directly after, so somebody whose only permission is wb.view lands on the
  // application's own report rather than the SAP comparison of it.
  "weighbridge-sap": 69,
  "operations": 70,
  "workforce": 80,
  // Below the dashboards on purpose: it is open to everyone, so ranking it
  // first would land every user on the weather map instead of their own work.
  "weather": 85,
  "access-control": 90,
  // Last, beside the screen it shares a permission with. Nobody should ever
  // land here: it reports on work rather than being any.
  "usage": 92,
  // Dead last. It is no longer open to everyone (migration 210), but the rank
  // stays where it is: whoever holds it holds it as well as a dashboard, and
  // landing them on a table of table names instead of their figures would be
  // the wrong greeting.
  "data-health": 94,

  /* THE ENTRY FORMS RANK BELOW EVERYTHING, which is the point of the numbers
     here. Most of them open to anyone holding dashboard.mis, so a high rank
     would land every MIS user on a blank entry form instead of their
     dashboard. Nobody should ever land on one of these: you go to a form to
     type something, which means you arrived with an intention.

     They keep the order the header menu listed them in, not frequency order.
     People have learnt where each one sits in that list, and the whole point
     of this change is that the list got too long to scan — reordering it at
     the same time would mean relearning it twice. */
  "entry-prev-day": 100,
  "entry-stock": 101,
  "entry-reserve": 102,
  "entry-rom": 103,
  "entry-rom-stack": 104,
  "entry-desilting": 105,
  "entry-oee-master": 106,
  "entry-shifting-actual": 107,
  "entry-shifting-plan": 108,
  "entry-dewatering": 109,
  "entry-hourly": 109.5,   // between Dewatering and the rate, which stays last
  "entry-dsr": 109.7,      // after Hourly Production, before the rate
  "entry-cob-analysis": 109.8,  // after the Daily Shift Report, before the rate
  // Last of the eleven, matching its place on the rail: a rate is set a few
  // times a year, not daily.
  "entry-fecr-rate": 110,
};

const LANDING_ORDER = (Object.keys(LANDING_RANK) as AppPage[])
  .sort((a, b) => LANDING_RANK[a] - LANDING_RANK[b]);

export interface AccessLike {
  allowed_pages?: string[];
  permissions?: string[];
}

export function canOpen(user: AccessLike | null | undefined, page: AppPage): boolean {
  if (!user) return false;

  // Signed in is the whole requirement here.
  if (OPEN_PAGES.has(page)) return true;

  const needed = PAGE_PERMISSION[page];
  if (needed) {
    const held = user.permissions ?? [];
    return needed.some((code) => held.includes(code));
  }

  // A dashboard. Absent means an old session and is tolerated; an empty list
  // is an answer, and the answer is no.
  const allowed = user.allowed_pages;
  if (allowed === undefined) return true;
  return allowed.includes(page);
}

/** Everything this person may open, in the order to offer it. */
export function openablePages(user: AccessLike | null | undefined): AppPage[] {
  return LANDING_ORDER.filter((page) => canOpen(user, page));
}

/** Where to send somebody who is on a page that is not theirs.
 *
 *  Null when there is nowhere to send them — which is a real state, not an
 *  error: a person with access to nothing should be told so rather than
 *  bounced around an empty application. */
export function landingPage(user: AccessLike | null | undefined): AppPage | null {
  return openablePages(user)[0] ?? null;
}
