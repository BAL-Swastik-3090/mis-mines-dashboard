# Equipment stages — a guide for the mine

**Kaliapani Chromite Mines · Equipment 360**
Written 15 December 2026. Figures in the examples are the register as it stood
that day — 98 machines — so they will not match your screen exactly.

---

## 1. What a stage is, and why it matters

Every machine on the register sits in exactly one **stage**. The stage is not
a label. It decides, every day, without anybody thinking about it:

- whether the machine appears on the morning pre-deployment sheet
- whether its hours and fuel count towards production figures
- whether manpower planning counts it
- whether anybody can be deployed on it

So a tipper left in the wrong stage is not an untidy record. It is a tipper
that either goes missing from the morning sheet, or sits in the availability
percentage making the fleet look worse than it is.

There are nine stages today. The mine controls the list — see §5.

| Stage | What it means |
|---|---|
| **Working** | In service and available |
| **In workshop** | Under maintenance or repair, expected back |
| **Standby** | Serviceable, held as a spare |
| **Idle** | Serviceable, but no work for it |
| **Off road** | Not expected back this month |
| **Cannibalised** | Stripped for parts |
| **Scrapped** | Written off |
| **De-hired** | Hired machine returned to its owner |
| **Disposed** | Sold, transferred, or removed from site |

---

## 2. Changing a machine's stage

**Equipment 360 → Equipment Registry → open a machine → Stage.**

When you change the stage, the form asks four things. Three of them are new,
and they exist because of what the register could not previously say.

### Since when

**This is the important one.** The date the machine actually changed stage —
not today.

Before this, every stage change was stamped with the day somebody got round to
typing it. A tipper that broke down on 22 November and was recorded on
15 December showed 23 days of work it spent parked. Every availability figure
over that period was wrong, and nothing anywhere said so.

So: put the real date. The form will not accept a date in the future, and it
will not accept a date before the machine's current stage began — if it says

> *This machine has been active since 13 Dec 2013, so it cannot have changed
> stage on 08 Dec 2013*

then the earlier stage has the wrong date and should be corrected first.

Leave it alone and it means today, which is right when you are recording
something as it happens.

### Reason

A list, specific to the stage you are moving to. Pick the closest one.

| Moving to | Reasons offered |
|---|---|
| **Working** | Back from repair · Newly commissioned · Taken off standby |
| **In workshop** | Routine service · Breakdown repair · Awaiting spares · Accident repair · Waiting for workshop capacity |
| **Standby** | Held as a spare · No operator available |
| **Idle** | No work allocated · Weather · Face not ready |
| **Off road** | Awaiting spares · Awaiting a decision on major repair · Accident — insurance claim open · Statutory hold (fitness, DGMS, pollution board) · Off-hire — awaiting return to owner · No work for it this season |
| **Cannibalised** | Stripped to keep others running · Beyond economic repair |
| **Scrapped** | Beyond economic repair · Accident write-off · Age — no longer serviceable |
| **De-hired** | Contract ended · No longer required · Rate not agreed on renewal · Taken off hire on performance · Owner withdrew the machine |
| **Disposed** | Sold · Scrapped and removed from site · Returned to owner (off-hire) · Transferred to another unit |

The list is editable — if the mine keeps reaching for "Other", add the reason
it actually needs rather than letting the real reason live in free text where
nothing can count it.

### Why the stage changed

Free text, and still required. The reason code is for counting; this is for
the next person. *"Hydraulic pump failed, spare ordered from Kolkata"* tells
somebody something that *Awaiting spares* does not.

### Expected back

Only appears for stages where the machine is coming back. It feeds planning:
a machine expected back on the 20th is a machine the plan can count on from
the 20th.

For Scrapped, Cannibalised, De-hired and Disposed the field does not appear,
and the form will refuse a return date if one is sent anyway.

### Reading as it went

Optional. The hours or kilometres on the clock when it stopped. Left blank,
the machine's current reading is used, which is almost always right.

---

## 3. The pre-deployment sheet

**Equipment 360 → Pre-deployment.**

### Which machines appear

Only machines in a stage marked **On sheet** — today that is *Working* and
*In workshop*, so **79 of 98**.

The other 19 are named under the tiles:

> **19** machines not counted above — 10 off road, 7 scrapped, 2 cannibalised
> · *which ones?*

Click it to see the fleet codes. This is why the tipper tile reads 33 of 44
while the register holds more: the missing eleven are off road or written off.

To change which stages appear, use the **Stages** button beside Excel. It
shows every stage with its machine count and a running total, so you can see
what a change adds before saving it.

### When the machine actually stopped

Pick a machine, choose **Running B/D** or **Long B/D**, and a **Stopped at**
box appears below the reason, with the length shown as you type — *down 4h
30m*.

Same problem as the stage date: a tipper that stopped at 06:30 and was
recorded at 11:00 used to be stamped 11:00, and four and a half hours of
downtime vanished — widest on exactly the mornings that were busiest.

- Leave it blank and it records now, as before.
- The future is refused, and so is anything more than a week back.
- **Select several machines first and the time applies to all of them.** Four
  machines stopped by one failed conveyor stopped together; typing the time
  four times is how they end up four minutes apart.

---

## 4. Reading the fleet at a glance

**Equipment Registry**, under the tiles, is the **BY STAGE** strip:

> `BY STAGE` **75** Working · **4** In workshop · **10** Off road ·
> **2** Cannibalised · **7** Scrapped — *89 in the fleet of 98 · 79 on the
> sheet* · `by class`

- Click any chip to filter the register to those machines.
- Click **by class** for the full breakdown — Tipper 42 working, 2 in
  workshop, 9 off road, 1 cannibalised, 6 scrapped, 60 in all.

The three figures on the right are the ones worth knowing: **98** on the
register, **89** still part of the fleet, **79** asked about each morning.

---

## 5. Changing the stage list itself

**Equipment Registry → Stages.**

Nine stages down the side, six switches across the top. Each switch is a
question the portal asks about a machine, and setting it here changes every
screen at once.

| Switch | What it decides |
|---|---|
| **In fleet** | Counts in production, fuel and manpower figures |
| **In service** | Counts in the register's *In service* filter |
| **On sheet** | The pre-deployment sheet asks about it each morning |
| **Can work** | Readiness lets a machine in this stage be deployed |
| **Returns** | The form offers a date it is expected back |
| **Write-off** | Only somebody with the write-off right may set it |

Read **down** a column, not across a row — "which stages count in the fleet"
is the question people actually have.

### Adding a stage

**+ Add a stage**, then a code and a name. The code is what every machine and
every history row stores, so it is letters, digits and underscores —
`DE_HIRED`, not `De hired`.

A new stage arrives **in the fleet and able to work, with everything else
off**. It changes no figure anywhere until you map it. That is deliberate: a
stage that moved production numbers the moment it was saved would be the worst
version of this.

### Two combinations the screen will not accept

- **On sheet without Can work** — the sheet would be asking the mine to
  declare a status for a machine that is not coming in.
- **In service without In fleet** — a stage nothing counts cannot be one the
  register calls in service.

### Retiring a stage

A stage can be switched off, but **not while machines are standing in it**.
Move them first; the screen will tell you how many there are.

Stages are never deleted. Machines and years of history point at these codes.

---

## 6. Who can do what

| Right | Roles that have it |
|---|---|
| Change a machine's stage | Anyone who can manage the register |
| **Write a machine off** — Scrapped, De-hired, Disposed | Management, Superadmin |
| **Edit the stage list** | Equipment Approver, Superadmin |
| Edit the stage reasons | Equipment Registrar, Equipment Approver, Superadmin |

Writing a machine off is a separate right from moving it between stages,
because it is the one direction it does not come back from. If you need it, an
Access Manager adds it to your role.

---

## 7. Three things worth knowing

**The date is the point.** Everything else here is convenience. The reason the
stage work was done is that for years the register recorded *when somebody
typed it*, not *when it happened* — and every availability and downtime figure
carried that error silently.

**Off road is a warning, not a bar.** A machine marked off road can still be
deployed; readiness warns rather than refuses. "Not expected back this month"
is a planning fact, and a machine patched up for a day happens.

**Nothing is hardcoded any more.** Before December 2026, fourteen places in
the system each kept their own list of which stages meant "not working". Two
screens disagreed about what "in service" meant and nobody could have noticed.
Those lists are now the switches in §5 — which is why mapping them correctly
matters, and why they are worth a look before anybody concludes a figure is
wrong.

---

*Questions about this screen go to the IT & Mines team.*
