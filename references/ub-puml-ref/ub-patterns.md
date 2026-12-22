# UB-Specific PUML Pattern Templates

> Load this file when diagramming any UB-specific flow (CMDQ, CtrlQ, mailbox, auxiliary bus probe, reset/RAS, CDMA data path, FWCTL, hot-plug). These are ready-to-use PUML templates — adapt participants and messages to the user's specific request.

## UB CMDQ Command Flow

Command path from auxiliary driver through UBASE to IMP (firmware) via the CMDQ channel (`ubase_cmd.c`). HW chip-internal details are omitted.

```
@startuml
title UB CMDQ Command Flow (via ubase_cmd.c)
autonumber

box "Auxiliary Driver" #dae8fc
  participant "Driver\n(e.g. UDMA)" as DRV
end box

box "UBASE" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
end box

box "External" #f5f5f5
  participant "IMP\n(firmware)" as IMP
  participant "HW\n(IO Die)" as HW
end box

== Command Submission ==
DRV -> UBASE : ubase_cmd_send_inout(opcode, in, out)
activate UBASE
UBASE -> CMDQ : enqueue command desc (CSQ)
activate CMDQ
CMDQ -> IMP : doorbell notify
activate IMP
IMP -> HW : register access
note right of IMP : chip-internal details omitted
HW --> IMP : result
IMP --> CMDQ : completion (CRQ writeback)
deactivate IMP
CMDQ --> UBASE : crq handler / return code
deactivate CMDQ
UBASE --> DRV : callback / return code
deactivate UBASE

note over DRV, HW : Synchronous CMDQ: caller blocks until IMP completes\nAsynchronous CMDQ: completion via EQ event callback

@enduml
```

## UB CtrlQ Message Flow (UBASE ↔ MAMI)

Control queue message path from auxiliary driver through UBASE to MAMI (管控面) via the CtrlQ channel (`ubase_ctrlq.c`). This is the management plane interaction, distinct from the CMDQ data/command plane to IMP.

```
@startuml
title UB CtrlQ Message Flow (via ubase_ctrlq.c)
autonumber

box "Auxiliary Driver" #dae8fc
  participant "Driver\n(e.g. UDMA)" as DRV
end box

box "UBASE" #e1d5e7
  participant "UBASE" as UBASE
  queue "CtrlQ" as CTRLQ #fff2cc
end box

box "External" #f5f5f5
  participant "MAMI\n(Mgmt Plane)" as MAMI
end box

== Sync Request ==
DRV -> UBASE : ubase_ctrlq_send_msg(msg)
activate UBASE
UBASE -> CTRLQ : enqueue base block (CSQ)
activate CTRLQ
CTRLQ -> MAMI : doorbell / IRQ notify
activate MAMI
MAMI -> MAMI : process message
note right of MAMI : service_type + opcode\nroutes to handler
MAMI --> CTRLQ : response (CRQ writeback)
deactivate MAMI
CTRLQ --> UBASE : crq handler callback
deactivate CTRLQ
UBASE --> DRV : response / return code
deactivate UBASE

== Async / Notify (MAMI → DRV) ==
MAMI -> CTRLQ : push message (CRQ)
activate CTRLQ
CTRLQ -> UBASE : crq service task
deactivate CTRLQ
activate UBASE
UBASE -> DRV : registered crq_handler callback
activate DRV
DRV --> UBASE : processed
deactivate DRV
deactivate UBASE

note over DRV, MAMI : CtrlQ supports: sync req, async req, notify, and response\nMAMI routes by service_type + opcode

@enduml
```

## UB Auxiliary Bus Probe Flow

Auxiliary device registration and driver probe sequence in the UB framework. Module-granularity: UBASE is one participant, IMP is the firmware.

```
@startuml
title UB Auxiliary Bus Probe Sequence
autonumber

participant "UBASE" as UBASE #e1d5e7
boundary "Auxiliary Bus" as AUXBUS #ffe6cc
participant "Aux Driver\n(e.g. UDMA)" as DRV #dae8fc
participant "IMP\n(firmware)" as IMP #f5f5f5

== Device Registration ==
UBASE -> AUXBUS : auxiliary_device_add(adev)
activate AUXBUS
AUXBUS -> DRV : probe(adev)
activate DRV

== Driver Initialization ==
DRV -> UBASE : query device capabilities
activate UBASE
UBASE -> IMP : CMDQ query cap
IMP --> UBASE : cap response
deactivate UBASE
UBASE --> DRV : capabilities
DRV -> UBASE : ub_alloc_irq_vectors()
DRV -> DRV : init business logic

== Probe Complete ==
DRV --> AUXBUS : 0 (success)
deactivate DRV
deactivate AUXBUS

@enduml
```

## UB Reset / RAS Error Handling Flow

RAS error detection and reset flow with `ub_error_handlers` callbacks. MAMI (管控面) coordinates the ELR reset via the CtrlQ channel.

```
@startuml
title UB RAS Error Handling & Reset Flow
autonumber

participant "HW\n(IO Die)" as HW #f5f5f5
participant "UBUS" as UBUS #e1d5e7
participant "Aux Driver" as DRV #dae8fc
participant "MAMI\n(Mgmt Plane)" as MAMI #f5f5f5

== Error Detection ==
HW -> UBUS : APEI interrupt (Category C error)
activate UBUS
UBUS -> DRV : ub_error_detected callback
activate DRV
DRV --> UBUS : UBUS_ERS_RESULT_NEED_RESET
deactivate DRV

== Reset Sequence ==
UBUS -> DRV : ub_reset_prepare(uent)
activate DRV
DRV --> UBUS : prepared
deactivate DRV

UBUS -> MAMI : notify reset required (via CtrlQ)
activate MAMI
MAMI -> HW : ELR (Entity Level Reset)
HW --> MAMI : reset complete
MAMI --> UBUS : reset done
deactivate MAMI

UBUS -> DRV : ub_reset_done(uent)
activate DRV
DRV --> UBUS : done
deactivate DRV

== Recovery ==
UBUS -> DRV : ub_resource_enabled(uent)
activate DRV
DRV --> UBUS : recovered
deactivate DRV
deactivate UBUS

note over HW, MAMI : ELR = Entity Level Reset\nreset_prepare → ELR → reset_done → resource_enabled

@enduml
```

## UB CDMA Data Path Flow

CDMA read/write transaction at module granularity: APP → CDMA → UBASE → IMP/HW, including completion event handling. HW chip-internal details are omitted.

```
@startuml
title CDMA Read/Write Transaction Flow
autonumber

actor "Application" as APP #dae8fc
participant "CDMA" as CDMA #dae8fc
participant "UBASE" as UBASE #e1d5e7
participant "IMP\n(firmware)" as IMP #f5f5f5
participant "HW\n(IO Die)" as HW #f5f5f5

== Setup (via CMDQ) ==
APP -> CDMA : cdma_api (read/write)
activate CDMA
CDMA -> UBASE : ubase_cmd_send_inout (create JFS/JFC)
activate UBASE
UBASE -> IMP : CMDQ command
IMP -> HW : configure queue
HW --> IMP : done
IMP --> UBASE : response
deactivate UBASE
UBASE --> CDMA : context ready
deactivate CDMA

== Data Transfer ==
APP -> CDMA : DMA operation (WQE to JFS)
activate CDMA
CDMA -> HW : doorbell (WQE submit)
activate HW
note right of HW : chip-internal details omitted
HW -> HW : execute read/write
HW --> CDMA : completion event (CE/AE)
deactivate HW
CDMA --> APP : transaction result
deactivate CDMA

note over APP, HW : CE = Completion Event\nAE = Asynchronous Event

@enduml
```

## UB FWCTL Debug Query Flow

Debug query path from the userspace `ubctl` tool through `ub_fwctl` to IMP (firmware) via the CMDQ channel.

```
@startuml
title UB FWCTL Debug Query Flow
autonumber

actor "ubctl (user)" as UBCTL #dae8fc
participant "FWCTL\n(kernel)" as FWCTL #dae8fc

box "UBASE Driver" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ #fff2cc
end box

participant "IMP\n(firmware)" as IMP #f5f5f5

== Command Path ==
UBCTL -> FWCTL : open("/dev/fwctl/fwctlNN")
UBCTL -> FWCTL : ioctl(debug command)
activate FWCTL
FWCTL -> UBASE : ubase_cmd_send_inout(opcode)
activate UBASE
UBASE -> CMDQ : enqueue
CMDQ -> IMP : doorbell
activate IMP
IMP -> IMP : read registers
IMP --> CMDQ : response
deactivate IMP
CMDQ --> UBASE : completion
deactivate UBASE
UBASE --> FWCTL : register data
FWCTL --> UBCTL : ioctl return (data)
deactivate FWCTL
UBCTL -> FWCTL : close(fd)

note over UBCTL, IMP : ub_fwctl provides query-only functions\nNo configuration via FWCTL

@enduml
```

## UB Hot-Plug Flow

Hot-plug/hot-unplug sequence managed by the UBUS driver at module granularity.

```
@startuml
title UB Hot-Plug Flow
autonumber

participant "HW\n(IO Die)" as HW #f5f5f5
participant "UBUS" as UBUS #e1d5e7
participant "UB Device\nDriver" as DRV #dae8fc
boundary "sysfs" as SYSFS #ffe6cc
actor "Admin" as ADM #dae8fc

== Hot Insertion ==
HW -> UBUS : button event (insert)
activate UBUS
UBUS -> HW : power on slot, detect device
HW --> UBUS : device present
UBUS -> DRV : probe new device
activate DRV
DRV --> UBUS : probe success
deactivate DRV
UBUS -> SYSFS : expose device attrs
deactivate UBUS

== Hot Removal ==
alt via button
  HW -> UBUS : button event (remove)
else via sysfs
  ADM -> SYSFS : echo 1 > .../hotplug_remove
  SYSFS -> UBUS : trigger removal
end
activate UBUS
UBUS -> DRV : remove
activate DRV
DRV --> UBUS : removed
deactivate DRV
UBUS -> HW : power off slot
deactivate UBUS

@enduml
```
