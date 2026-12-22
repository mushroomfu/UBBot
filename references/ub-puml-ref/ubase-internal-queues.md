# UBASE Internal Queues — CMDQ / CtrlQ Grouping Constraint

> Load this file when diagramming any UB flow that involves CMDQ or CtrlQ. Defines the mandatory grouping rule: CMDQ and CtrlQ are **internal components of UBASE**, not standalone participants.

## Rule

**CMDQ and CtrlQ are internal components of UBASE.** They MUST be declared inside the UBASE `box` group, using the `queue` participant type. They MUST NOT appear as standalone participants outside the UBASE box.

### Why

- CMDQ (`ubase_cmd.c`) and CtrlQ (`ubase_ctrlq.c`) are compiled into the UBASE driver module.
- They are implementation details of how UBASE communicates with IMP (via CMDQ) and MAMI (via CtrlQ).
- Placing them outside the UBASE box misrepresents the system boundary — they are not separate modules.
- Grouping them inside UBASE visually communicates that UBASE owns these communication channels.

### Correct Pattern (from ubase_probe.puml)

Reference file: `ubase_probe.puml` in the kernel source tree.

```
box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
  queue "CtrlQ" as CTRLQ #fff2cc
end box
```

Key points:
- UBASE, CMDQ, CtrlQ are all inside the **same** `box` block.
- UBASE is declared as `participant`; CMDQ and CtrlQ are declared as `queue`.
- The box uses the UB core color (`#e1d5e7` purple).
- CMDQ and CtrlQ use the queue/buffer color (`#fff2cc` yellow).

### Full Example with External Participants

```
box "Auxiliary Driver" #dae8fc
  participant "Driver\n(e.g. UDMA)" as DRV
end box

box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
  queue "CtrlQ" as CTRLQ #fff2cc
end box

box "External" #f5f5f5
  participant "IMP\n(firmware)" as IMP
  participant "MAMI\n(Mgmt Plane)" as MAMI
  participant "HW\n(IO Die)" as HW
end box

DRV -> UBASE : ubase_cmd_send_inout(opcode)
UBASE -> CMDQ : enqueue command desc
CMDQ -> IMP : doorbell notify
IMP --> CMDQ : completion
CMDQ --> UBASE : return code
UBASE --> DRV : callback

DRV -> UBASE : ubase_ctrlq_send_msg(msg)
UBASE -> CTRLQ : enqueue message
CTRLQ -> MAMI : doorbell / IRQ notify
MAMI --> CTRLQ : response
CTRLQ --> UBASE : callback
UBASE --> DRV : response
```

## Common Mistakes

### Mistake 1 — CMDQ/CtrlQ as standalone participants

```
' WRONG: CMDQ is outside the UBASE box
participant "UBASE" as UBASE #e1d5e7
queue "CMDQ" as CMDQ #fff2cc

UBASE -> CMDQ : enqueue
```

**Fix:** Wrap UBASE and CMDQ in the same `box`:

```
box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
end box
```

### Mistake 2 — Only one queue inside UBASE box, other outside

```
' WRONG: CMDQ inside, CtrlQ outside
box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
end box
queue "CtrlQ" as CTRLQ #fff2cc
```

**Fix:** Both CMDQ and CtrlQ go inside the UBASE box. If a diagram only uses one of them, only that one needs to be declared — but it must still be inside the box.

### Mistake 3 — Using `participant` type for CMDQ/CtrlQ

```
' WRONG: using participant instead of queue
box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  participant "CMDQ" as CMDQ #fff2cc
  participant "CtrlQ" as CTRLQ #fff2cc
end box
```

**Fix:** Use `queue` type — CMDQ and CtrlQ are communication channels, not processing modules:

```
box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
  queue "CtrlQ" as CTRLQ #fff2cc
end box
```

### Mistake 4 — Separate boxes for CMDQ and CtrlQ

```
' WRONG: splitting CMDQ and CtrlQ into separate boxes
box "UBASE" #e1d5e7
  participant "UBASE" as UBASE
end box
box "CMDQ" #fff2cc
  queue "CMDQ" as CMDQ
end box
box "CtrlQ" #fff2cc
  queue "CtrlQ" as CTRLQ
end box
```

**Fix:** One box for UBASE + its internal queues:

```
box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
  queue "CtrlQ" as CTRLQ #fff2cc
end box
```

## When Only One Queue Is Needed

If a diagram only involves CMDQ (no CtrlQ), declare only CMDQ inside the UBASE box. Same for CtrlQ-only diagrams. Do not declare unused queues.

```
' CMDQ-only diagram
box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
end box
```

## EQ (Event Queue) — Also Internal to UBASE

EQ (AEQ/CEQ) is also an internal component of UBASE. When shown in a diagram, it follows the same rule:

```
box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
  queue "CtrlQ" as CTRLQ #fff2cc
  queue "EQ" as EQ #fff2cc
end box
```

Only declare the queues that are actually used in the diagram's message flow.
