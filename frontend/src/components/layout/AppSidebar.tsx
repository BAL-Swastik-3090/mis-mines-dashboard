"use client";
import { useState } from "react";
import { Activity, BarChart3, Boxes, Calculator, CalendarRange, ChevronDown, ChevronLeft, ChevronRight, ClipboardCheck, ClipboardPaste, ClipboardPen, CloudSun, Database, DoorOpen, Droplets, ExternalLink, Gauge, Layers, LayoutDashboard, LineChart, Network, Radar, Receipt, Scale, ShieldCheck, Sigma, Forklift, Sparkles, Timer, Users, Wrench, Zap } from "lucide-react";
import { useAppPage, type AppPage } from "@/contexts/useAppPage";
import { canOpen } from "@/contexts/pageAccess";
import { useSidebar }               from "@/contexts/useSidebar";
import { useAuth }                  from "@/contexts/useAuth";
import { useDataHealth } from "@/hooks/useDataHealth";
import { HOTO_TABS } from "./hotoNav";
import { PLAN_TABS } from "./planNav";
import { ENTRY_TABS } from "./entryNav";

/** A nav entry is EITHER an internal page or an external link — never both.
 *
 *  External links deliberately stay out of the AppPage union and out of
 *  MainLayout's switch. `page` is persisted to localStorage, so if PR/PO were a
 *  page value, a user whose last click was PR/PO would reload into a blank
 *  screen with no section to render. */
export type NavItem =
  /** `tag` is a short word printed beside the label, for a section that is
   *  on the screen but not yet signed off — "UAT" while the numbers are
   *  still being checked against SAP by the people who own them. It is a
   *  claim about the state of the section, not decoration, so it is removed
   *  when that stops being true rather than left to go stale. */
  | { kind: "page"; id: AppPage;  label: string; icon: React.ElementType;
      tag?: string }
  /** `need` is a permission code. A link is still access: the application it
   *  opens has its own login, but putting the shortcut in front of somebody is
   *  telling them the door is theirs. Without it the entry is open to anyone
   *  signed in, which is right for something like a public notice and wrong
   *  for procurement. */
  | { kind: "link"; href: string; label: string; icon: React.ElementType;
      need?: string }
  /** A heading with pages under it. The heading is NOT a page of its own —
   *  clicking it opens the first child — because a parent that is also a
   *  destination gives the same label two meanings and leaves the reader
   *  guessing which one a click will pick.
   *
   *  Children carry no icon. Indentation and the parent's icon already say
   *  where they belong, and a second column of icons in a 200px rail turns a
   *  short list into a pattern to decode. */
  | { kind: "group"; id: string; label: string; icon: React.ElementType;
      tag?: string; children: { id: AppPage; label: string }[] };

const NAV_ITEMS: NavItem[] = [
  { kind: "page", id: "executive-summary", label: "Executive Summary",        icon: ClipboardCheck  },
  { kind: "page", id: "equipment-availability", label: "Equipment Availability", icon: Forklift },
  { kind: "page", id: "mis",             label: "MIS Dashboard",              icon: LayoutDashboard },
  { kind: "page", id: "weather",         label: "Weather Forecast",           icon: CloudSun        },
  { kind: "page", id: "oee",             label: "OEE",                        icon: Activity        },
  // Its own entry, directly under the screen it came out of, so somebody
  // reading what the shortfall cost does not have to walk through four
  // machine tables to reach it. Same permission as OEE — see pageAccess.
  { kind: "page", id: "lcm",             label: "LCM",                        icon: Layers          },
  { kind: "page", id: "intelligence",    label: "Intelligence",               icon: Sparkles        },
  { kind: "page", id: "amira",           label: "AMIRA Accounting",           icon: Calculator      },
  // Directly below AMIRA, as asked: AMIRA says what the mine lost in metal,
  // this says what it paid in royalty and freight on water it never sold.
  { kind: "page", id: "moisture-loss",   label: "Moisture Loss",              icon: Droplets,
    // UAT until the mine settles two things the screen already names: NMET
    // at 3% from the royalty master against the 2% their own workbook uses,
    // and the 941.58 MT of Oct-25 concentrate their sheet priced by hand at
    // the MG-fines rate. The calculation itself replays their FY2025-26 to
    // +0.58%. Take the tag off when they have signed those off, not before.
    tag: "UAT" },
  // UAT at the mine's instruction, 26 Dec 2026: the section is on the screen
  // but its numbers are not signed off by the people who own them. Take the
  // tag off when they say so, not on a deploy.
  { kind: "page", id: "six-sigma",       label: "Six Sigma Analysis",         icon: Sigma,
    tag: "UAT" },
  // Right below Six Sigma, as asked: the dashboard over the Hourly Production form.
  { kind: "page", id: "hourly-mis",      label: "Hourly Production MIS",      icon: Timer           },
  { kind: "page", id: "market",          label: "Market Watch",               icon: LineChart       },
  { kind: "page", id: "fuel-management", label: "Fuel Management",            icon: Gauge           },
  { kind: "page", id: "ev-tracking",     label: "EV Tracking",                icon: Zap             },
  { kind: "page", id: "product-costing", label: "Product Costing",            icon: Calculator      },
  // Procurement, built by another IT team. Every role that existed before this
  // permission was added already holds it, so nobody lost a shortcut they were
  // using; the roles that should not see it simply are not given it.
  // A DIFFERENT THING FROM THE LINK BELOW IT, and named so they cannot be
  // confused. "PR/PO Status" is the other team's application and leaves this
  // one; "PR to Payment" is a page of this dashboard, following a released
  // requisition through RFQ, evaluation, NFA, PO, receipt, invoice and
  // payment, with the stage derived from whatever evidence exists.
  { kind: "page", id: "pr-po",           label: "PR to Payment",              icon: Receipt,
    tag: "UAT" },

  /* ── Handover, as one thing ────────────────────────────────────────────
     Six flat entries took a quarter of the rail and put "approve a tablet",
     done a handful of times a year, in the same list as "what is happening
     this shift", read every morning. One heading, and the children ordered
     by how often somebody actually opens them: the running shift, then the
     record of what happened, then the workshop's queue, and the setup
     screens last.

     The children drop the "HOTO" prefix. The heading already says it, and
     repeating it six times down an indented list is six words of noise in a
     200px rail.

     No UAT tag since 10 Dec 2026: the module was accepted and released with
     the 0.4.0 tablet app. */
  { kind: "group", id: "hoto", label: "HOTO", icon: DoorOpen,
    children: HOTO_TABS.map(({ id, label }) => ({ id, label })) },
  /* The three plans the mine files, grouped because they are one job done by
     two departments: PPIC types despatch and COB, Geology types excavation.
     Their figures moved onto this platform in migrations 127 and 128 and have
     been READ from here since; until these screens existed nothing wrote
     them, and the copy the two of them were still filing stopped reaching the
     dashboard. */
  { kind: "group", id: "plans", label: "Plans", icon: ClipboardPaste, tag: "NEW",
    children: PLAN_TABS.map(({ id, label }) => ({ id, label })) },
  /* Every form the mine fills in, as one section.
     Ten entries in a three-dot menu in the header had outgrown a menu: it is
     the length of the whole rail, it is unordered as far as a reader can tell,
     and — the part that mattered — nothing in it was gated, so every signed-in
     account saw all ten. Here each form is a page, which is what lets canOpen
     decide per form; see entryNav.ts. The menu stays as a shortcut and now
     draws from this same list. */
  { kind: "group", id: "daily-entry", label: "Daily Entry Hub", icon: ClipboardPen,
    children: ENTRY_TABS.map(({ id, label }) => ({ id, label })) },
];

/* Two administration entries, split by audience rather than merged for tidiness.
   Access Control is an IT concern answered rarely; MineHub is operational work
   done daily. Both sit outside the page matrix — the screen that grants access
   must not be something you can revoke from yourself. */
const ACCESS_ITEM: NavItem =
  { kind: "page", id: "access-control", label: "Access Control", icon: ShieldCheck };

/* The organisation sits above the registers because everything in them is held
   against a department: a machine, a person, and soon a crate of bearings. A
   register whose owning department has no head is a register nobody answers
   for, and this is the screen that says so. */
/* Usage sits below Access Control and shares its permission. Access Control
   says who may do what; Usage says who did. */
/* Last in the rail and open to everyone, like the forecast. The page banners
   tell you that a screen you opened is stale; this is the one place that
   answers "what is behind anywhere", which is how a feed stopped for three
   months without anybody noticing. */
const DATA_HEALTH_ITEM: NavItem =
  { kind: "page", id: "data-health", label: "Data Health", icon: Database };

const USAGE_ITEM: NavItem =
  { kind: "page", id: "usage", label: "Usage", icon: BarChart3 };

/* Next to Capacity. Capacity says what the fleet could move; this says
   which of it will be in the workshop while you are counting on it. */
const PM_ITEM: NavItem =
  { kind: "page", id: "pm-plan", label: "PM Plan", icon: Wrench };

const ORG_ITEM: NavItem =
  { kind: "page", id: "organisation", label: "Organisation", icon: Network };

const PLATFORM_ITEM: NavItem =
  // The id stays "minehub": roles are granted against it and the router
  // switches on it. Only what people read changes.
  { kind: "page", id: "minehub", label: "Equipment 360", icon: Boxes };

const CAPACITY_ITEM: NavItem =
  // Between the machines and the people, because it is about both: what the
  // fleet can move depends on the buckets in Equipment 360 and the crews in
  // Manpower.
  { kind: "page", id: "capacity", label: "Capacity", icon: Gauge };

const MANPOWER_ITEM: NavItem =
  { kind: "page", id: "manpower", label: "Manpower", icon: Users };

/* The gate is the security officer's screen, not the weighbridge operator's,
   and it sits before the bridge because that is the order of the day: a
   vehicle is admitted, then it hauls. */
const GATE_ITEM: NavItem =
  { kind: "page", id: "gate", label: "Gate", icon: DoorOpen };

/* The weighbridge is somebody's whole shift, so it sits with the operational
   screens rather than the registers.

   TWO REPORTS OF THE SAME WEIGHINGS, from the two systems that recorded them.
   "Report from Application" is this platform's own record — the screen the
   operator fills all shift — and it is first because it is the one that is
   live. "Report from SAP" is what reached SAP, which is the comparison, not
   the source.

   The id of the first child stays "weighbridge": roles are granted against
   it, MainLayout switches on it, and it is persisted in every user's session.
   Renaming it to match the new label would sign everybody out of the screen
   they were on and cost every role its permission. Only what people read
   changes. */
const WEIGHBRIDGE_ITEM: NavItem = {
  kind: "group", id: "weighbridge-group", label: "Weighbridge", icon: Scale,
  children: [
    { id: "weighbridge",     label: "Report from Application" },
    { id: "weighbridge-sap", label: "Report from SAP" },
  ],
};

/* Shift Control is daily work for a supervisor rather than administration, so it
   sits with the operational pages and behind its own permission — the board
   names who is on which machine. */
const OPERATIONS_ITEM: NavItem =
  { kind: "page", id: "operations", label: "Shift Control", icon: Radar };

/* The roster is planning rather than running: it deals in days nobody has
   worked yet, which is why it is its own page and its own permission rather
   than a sixth tab on the shift board. */
const WORKFORCE_ITEM: NavItem =
  { kind: "page", id: "workforce", label: "Workforce Planning", icon: CalendarRange };

/* The freshness dot. Read here as well as on the page banner, because a
   banner only warns whoever already opened the screen — the point of the dot
   is to say that OEE is behind to somebody who is looking at Despatch. The
   hook is shared, so this costs no extra request. */
const ITEM_BASE =
  "w-full flex items-center gap-3 px-3 py-2.5 transition-colors duration-150 relative group";

/** The entries this user may open, in the order the sidebar draws them.
 *
 *  Exported because the command palette offers the same list. Two lists would
 *  be two answers to "what can I open", and the one nobody looked at would be
 *  the one that went stale -- a palette offering a screen that 403s reads as a
 *  broken platform rather than a closed door.
 */
export function useVisibleNav(): NavItem[] {
  const user = useAuth((s) => s.user);
  return buildNav(user);
}

function buildNav(user: ReturnType<typeof useAuth.getState>["user"]): NavItem[] {
  /* Only the pages this user may open. The same rule is enforced on the API, so
     this hides entries that would 403 anyway rather than being the gate itself
     — but hiding them matters: a tab that opens onto its own error message
     reads as a broken platform rather than a closed door.

     canOpen draws the absent/empty distinction that this used to get wrong. */
  const items: NavItem[] = [
    ...NAV_ITEMS.flatMap<NavItem>((i) => {
      // `i.kind === "link" ||` used to end the test here, which drew every
      // external link for everybody regardless of what they held.
      if (i.kind === "link") {
        return (!i.need || (user?.permissions ?? []).includes(i.need)) ? [i] : [];
      }

      /* A HEADING HAS NO PERMISSION OF ITS OWN. It is not a page, so asking
         canOpen about its id asks about a page that does not exist and the
         answer is always no -- which silently removed the whole HOTO section
         from every rail the moment it became a group.

         Its access is its children's: show the heading if the user may open
         at least one, and show only the ones they may. A heading that
         survives with no children under it would be a dead end. */
      if (i.kind === "group") {
        const children = i.children.filter((c) => canOpen(user, c.id));
        return children.length ? [{ ...i, children }] : [];
      }

      return canOpen(user, i.id) ? [i] : [];
    }),
    // Permission, not role name — a role created in the UI reaches these entries
    // without any code change.
    //
    // Ordered the way the work runs, not the way the features were built.
    // MineHub is the register everything else refers to, so it comes first;
    // then the shift being run today; then the roster that decides who runs the
    // next one. Access Control is last because it is opened about twice a
    // month, and a screen that rare sitting above daily work is a screen people
    // learn to scroll past.
    ...(canOpen(user, "organisation") ? [ORG_ITEM] : []),
    ...(canOpen(user, "minehub") ? [PLATFORM_ITEM] : []),
    ...(canOpen(user, "capacity") ? [CAPACITY_ITEM] : []),
    ...(canOpen(user, "pm-plan") ? [PM_ITEM] : []),
    ...(canOpen(user, "manpower") ? [MANPOWER_ITEM] : []),
    ...(canOpen(user, "gate") ? [GATE_ITEM] : []),
    ...(canOpen(user, "weighbridge") ? [WEIGHBRIDGE_ITEM] : []),
    ...(canOpen(user, "operations") ? [OPERATIONS_ITEM] : []),
    ...(canOpen(user, "workforce") ? [WORKFORCE_ITEM] : []),
    ...(canOpen(user, "access-control") ? [ACCESS_ITEM] : []),
    ...(canOpen(user, "usage") ? [USAGE_ITEM] : []),
    ...(canOpen(user, "data-health") ? [DATA_HEALTH_ITEM] : []),
  ];
  return items;
}

export default function AppSidebar() {
  const { page, setPage }      = useAppPage();
  const { collapsed, toggle, mobileOpen, closeMobile } = useSidebar();
  const user                   = useAuth((s) => s.user);
  const items                  = buildNav(user);
  const { data: health }       = useDataHealth();

  /* Which groups the user has opened or shut by hand. A group with no entry
     here follows the page: it is open when one of its children is the current
     screen. Deliberately NOT persisted and NOT seeded — the default is derived
     rather than stored, so a group can never be left shut over the very page
     the user is looking at. */
  const [openGroups, setOpenGroups] =
    useState<Record<string, boolean>>({});

  /* DELIBERATELY QUIET. This was a red pip, and red in a navigation rail reads
     as "this screen is broken, go there now" to every user who passes it —
     which is wrong twice over: the screen works, and stale data is the mine's
     own entry to catch up on rather than an emergency. The marker is now a
     faint neutral pip in the same family as the rail itself. Somebody looking
     for it finds it; nobody else is pulled towards it, and the header button
     is where the actual dates are.

     No colour by severity either. A three-day gap and a ninety-nine-day gap
     are a different conversation, not a different glance — the Data Health
     page ranks them, the rail only says "there is something here". */
  const dotTone = (id: AppPage): string | null => {
    const st = health?.sections?.[id]?.status;
    if (!st || st === "ok") return null;
    return st === "stale" ? "bg-white/45" : "bg-white/25";
  };

  const dotTitle = (id: AppPage): string => {
    const sec = health?.sections?.[id];
    if (!sec) return "";
    const n = sec.stale_count;
    return n === 1
      ? "1 data feed behind — see the freshness button in the header"
      : `${n} data feeds behind — see the freshness button in the header`;
  };

  return (
    <>
      {/* ON A PHONE THE RAIL IS A DRAWER, NOT A COLUMN.
          Below 768px the page is given the whole screen (--side-w is 0 there)
          and the rail slides over it instead of beside it. The backdrop is
          what makes it dismissable: twenty nav rows over the dashboard with
          no way back except the hamburger is a trap, and tapping beside a
          drawer to close it is what a drawer is expected to do.
          aria-hidden because it is decoration -- the Escape key and the
          hamburger are the real controls. */}
      {mobileOpen && (
        <div
          onClick={closeMobile}
          aria-hidden="true"
          className="md:hidden fixed inset-0 top-[var(--header-h)] z-30 bg-black/50"
        />
      )}

    {/* max-md:w-[200px] — the phone ignores the desk's collapse preference: a
        56px strip of icons laid over the page helps nobody, so the drawer
        always opens full width. Closed, it sits entirely off the left edge. */}
    <aside
      className={`
        fixed top-[var(--header-h)] left-0 bottom-0 z-40
        bg-[#1a2744] border-r border-white/10
        flex flex-col
        transition-[width,transform] duration-300 ease-in-out
        ${collapsed ? "w-[56px]" : "w-[200px]"}
        max-md:w-[200px]
        ${mobileOpen ? "max-md:translate-x-0" : "max-md:-translate-x-full"}
      `}
    >
      {/* Gold accent line — mirrors header */}
      <div className="h-[2px] bg-gradient-to-r from-[#c8960c] via-[#f5a623] to-transparent shrink-0" />

      {/* Group label — hidden when collapsed */}
      {!collapsed && (
        <div className="px-4 pt-3 pb-1.5 shrink-0">
          <span className="text-[10px] font-bold tracking-[.18em] text-white/30 uppercase font-condensed">
            Operations
          </span>
        </div>
      )}

      {/* Nav items */}
      <nav className="flex-1 overflow-y-auto overflow-x-hidden py-1 scrollbar-thin">
        {items.map((item) => {
          const { label, icon: Icon } = item;
          const isLink = item.kind === "link";
          const tag = "tag" in item ? item.tag : undefined;

          /* Label + collapsed tooltip are identical for both kinds. */
          const inner = (isActive: boolean) => (
            <>
              {isActive && (
                <span className="absolute left-0 top-1 bottom-1 w-[3px] rounded-r bg-[#f5a623]" />
              )}
              <Icon
                size={17}
                className={`shrink-0 transition-colors ${isActive ? "text-[#f5a623]" : "text-current"}`}
              />
              {!collapsed && (
                <span className="text-[12px] font-semibold tracking-wide leading-tight truncate font-condensed text-left">
                  {label}
                </span>
              )}
              {/* Sits next to the label rather than at the far right, where
                  the late-data dot already lives -- two marks sharing one
                  edge read as one control. */}
              {tag && !collapsed && (
                <span
                  title="Under user acceptance testing -- the figures are still being checked"
                  className="shrink-0 rounded-[3px] bg-[#f5a623]/15 px-1 py-px text-[9px]
                             font-bold uppercase leading-none tracking-wider text-[#f5a623]
                             ring-1 ring-inset ring-[#f5a623]/30">
                  {tag}
                </span>
              )}
              {/* Leaving-the-app marker. Without it this reads as another
                  section rather than a jump to someone else's application. */}
              {isLink && !collapsed && (
                <ExternalLink size={11} className="shrink-0 ml-auto opacity-45" />
              )}
              {/* Data behind this section is late. Drawn for the collapsed rail
                  too — a rail of icons is exactly when you cannot see which
                  screen needs attention — where it rides the icon's corner
                  instead of taking a column of its own. */}
              {!isLink && dotTone(item.id as AppPage) && (
                <span
                  title={dotTitle(item.id as AppPage)}
                  className={collapsed
                    ? `absolute left-[31px] top-[10px] h-1.5 w-1.5 rounded-full
                       ring-2 ring-[#1a2744] ${dotTone(item.id as AppPage)}`
                    : `ml-auto h-1.5 w-1.5 rounded-full shrink-0
                       ${dotTone(item.id as AppPage)}`}
                />
              )}
              {collapsed && (
                <span className="
                  pointer-events-none select-none
                  absolute left-[56px] top-1/2 -translate-y-1/2
                  bg-[#0f1c35] text-white text-[11px] font-semibold
                  px-2.5 py-1 rounded shadow-lg whitespace-nowrap
                  opacity-0 group-hover:opacity-100
                  transition-opacity duration-150
                  z-50 border border-white/10
                ">
                  {label}{tag ? ` · ${tag}` : ""}{isLink ? " ↗" : ""}
                </span>
              )}
            </>
          );

          /* External: never active, never touches the persisted page. */
          if (item.kind === "link") {
            return (
              <a
                key={item.href}
                href={item.href}
                target="_blank"
                rel="noopener noreferrer"
                title={collapsed ? label : undefined}
                className={`${ITEM_BASE} text-white/55 hover:text-white/90 hover:bg-white/5`}
              >
                {inner(false)}
              </a>
            );
          }

          /* A heading with pages under it. */
          if (item.kind === "group") {
            const activeChild = item.children.find((c) => c.id === page);
            const isOpen = openGroups[item.id] ?? Boolean(activeChild);
            return (
              <div key={item.id} className="relative">
                <button
                  onClick={() => {
                    /* THE HEADING OPENS THE SECTION. Expanding alone made the
                       first click do nothing useful: somebody who wants
                       handovers wants the shift board, and asking them to
                       click the heading and then its first child to get there
                       is a toll on the commonest journey in the section.

                       So it navigates — to the child already open, or the
                       first one THIS USER may open, which is not always the
                       first in the list. A heading that landed somebody on a
                       screen they have no access to would be worse than one
                       that only expanded.

                       It expands as well, except on the collapsed rail, which
                       has nowhere to draw the children. */
                    const target = activeChild?.id ?? item.children[0]?.id;
                    if (target) setPage(target);
                    if (!collapsed) setOpenGroups((g) => ({ ...g, [item.id]: true }));
                  }}
                  title={collapsed ? label : undefined}
                  className={`${ITEM_BASE} ${collapsed ? "" : "!pr-7"} ${activeChild
                    ? "bg-white/10 text-white"
                    : "text-white/55 hover:text-white/90 hover:bg-white/5"}`}
                >
                  {inner(Boolean(activeChild))}
                </button>

                {/* THE CHEVRON IS ITS OWN CONTROL, overlaid on the row's right
                    edge rather than nested inside it — a button inside a
                    button is not valid and the browser picks for you.

                    It exists because the heading now navigates: without a
                    separate handle there would be no way to fold a section
                    away again, and a list that only ever grows is how a rail
                    of twenty screens becomes unusable. */}
                {!collapsed && (
                  <button
                    onClick={() => setOpenGroups((g) => ({ ...g, [item.id]: !isOpen }))}
                    aria-expanded={isOpen}
                    aria-label={`${isOpen ? "Collapse" : "Expand"} ${label}`}
                    className="absolute right-1 inset-y-0 w-6 flex items-center
                               justify-center text-white/45 hover:text-white/90
                               hover:bg-white/10 rounded"
                  >
                    <ChevronDown
                      size={13}
                      className={`transition-transform ${isOpen ? "" : "-rotate-90"}`}
                    />
                  </button>
                )}

                {!collapsed && isOpen && item.children.map((child) => {
                  const on = page === child.id;
                  return (
                    <button
                      key={child.id}
                      onClick={() => setPage(child.id)}
                      className={`${ITEM_BASE} !pl-[38px] !py-1.5 ${on
                        ? "text-white"
                        : "text-white/45 hover:text-white/80 hover:bg-white/5"}`}
                    >
                      {/* The rail's active marker is a bar at the very left
                          edge. On a child that would point at the group, so
                          the child marks itself where it actually begins. */}
                      <span className={`shrink-0 h-1 w-1 rounded-full
                        ${on ? "bg-[#f5a623]" : "bg-white/25"}`} />
                      <span className="text-[11.5px] font-semibold tracking-wide
                                       leading-tight truncate font-condensed text-left">
                        {child.label}
                      </span>
                      {dotTone(child.id) && (
                        <span
                          title={dotTitle(child.id)}
                          className={`ml-auto h-1.5 w-1.5 rounded-full shrink-0
                                      ${dotTone(child.id)}`}
                        />
                      )}
                    </button>
                  );
                })}
              </div>
            );
          }

          const isActive = page === item.id;

          return (
            <button
              key={item.id}
              onClick={() => setPage(item.id)}
              title={collapsed ? label : undefined}
              className={`${ITEM_BASE} ${isActive
                ? "bg-white/10 text-white"
                : "text-white/55 hover:text-white/90 hover:bg-white/5"}`}
            >
              {inner(isActive)}
            </button>
          );
        })}
      </nav>

      {/* Who is signed in, and Sign out, both moved to the top bar.
          They lived here with every role printed as a badge, and somebody
          holding several — Sudip Hazra holds several — lost half the rail
          to them, pushing the navigation this sidebar exists for out of
          sight. An avatar in the header costs the same whatever anybody
          holds. See ProfileMenu. */}



      {/* Collapse toggle */}
      <div className="border-t border-white/10 shrink-0">
        <button
          onClick={toggle}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="w-full flex items-center justify-center py-3 text-white/40 hover:text-white/80 hover:bg-white/5 transition-colors"
        >
          {collapsed
            ? <ChevronRight size={16} />
            : (
              <span className="flex items-center gap-2 text-[11px] font-semibold text-white/40">
                <ChevronLeft size={15} />
                Collapse
              </span>
            )
          }
        </button>
      </div>
    </aside>
    </>
  );
}
