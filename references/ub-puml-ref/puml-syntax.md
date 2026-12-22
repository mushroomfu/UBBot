# PlantUML Sequence Diagram Syntax Reference

> Load this file when unsure about PUML syntax (participants, messages, activation, grouping, notes, styling, box grouping) or when you need common pattern examples.

## Participants

```
@startuml
actor User as U
participant "Web Server" as WS #dae8fc
boundary "API Gateway" as GW #ffe6cc
control "Order Service" as OS
database "PostgreSQL" as DB #d5e8d4
queue "Message Queue" as MQ #fff2cc
collections "Worker Pool" as WP
@enduml
```

## Messages

```
U -> WS : HTTP request          ' sync call
WS -> GW : forward               ' sync call
GW -> OS : processOrder()        ' sync call
OS -> DB : INSERT order          ' sync call
DB --> OS : row id               ' return (dashed)
OS --> GW : order confirmation   ' return
GW --> WS : 200 OK               ' return
WS --> U : response              ' return

' Async / fire-and-forget
OS ->> MQ : publish event        ' async (double arrowhead)
MQ ->> WP : consume              ' async delivery

' Self-message
OS -> OS : validateInput()
```

## Activation (lifeline bars)

```
' Explicit form
OS -> DB : query
activate OS
activate DB
DB --> OS : result
deactivate DB
deactivate OS

' Shorthand form (preferred for brevity)
OS -> DB ++ : query
DB --> OS -- : result
```

## Grouping

```
' Conditional
alt success
  OS -> DB : commit
else failure
  OS -> DB : rollback
  OS -[#f8cecc]> GW : error
end

' Loop
loop for each item
  OS -> DB : insert item
end

' Optional
opt cache enabled
  OS -> DB : check cache
end

' Parallel
par
  OS -> DB : write audit log
else
  OS -> MQ : publish event
end

' Break (stop flow on condition)
break validation fails
  OS -> GW : 400 Bad Request
end

' Generic group
group Data Processing
  OS -> DB : transform
  DB -> DB : apply rules
end
```

## Notes

```
note over U, WS : HTTPS/TLS
note left of OS : checks inventory first
note right of DB #fff2cc : ACID transaction
note over OS, DB : begin transaction

' Note on a specific message
OS -> DB : query
note right
  complex query with
  multiple joins
end note
```

## Dividers and References

```
== Authentication Phase ==
U -> GW : login(token)
GW -> OS : validate(token)

== Order Processing ==
U -> GW : createOrder()

ref over OS, DB : see detail diagram
```

## Styling

```
skinparam sequenceMessageAlign center
skinparam responseMessageBelowArrow true
skinparam maxMessageSize 150
skinparam sequenceArrowThickness 1
skinparam roundCorner 10

' NOTE: Do NOT use skinparam ParticipantPadding or skinparam BoxPadding.
' Use CSS <style> block instead to avoid deprecation warnings:
<style>
  diagram {
    ParticipantPadding 10
    BoxPadding 10
  }
</style>

' Hide footer
hide footbox

' Auto-number messages
autonumber

' Theme (optional)
!theme cerulean
```

## Box Grouping

Group participants into visual boxes to show system boundaries:

> **Syntax note:** `box` groupings MUST be closed with `end box`, NOT bare `end`. This is different from `alt`/`loop`/`opt`/`par`/`break`, which close with bare `end`. Using `end` to close a `box` causes the parse error "Cannot create group".

```
box "Client" #dae8fc
  actor User as U
  participant "Browser" as BR
end box

box "Backend" #d5e8d4
  participant "API Gateway" as GW
  participant "Order Service" as OS
end box

box "Data Layer" #fff2cc
  database "PostgreSQL" as DB
  queue "Kafka" as KF
end box

U -> BR : click
BR -> GW : request
GW -> OS : process
OS -> DB : query
OS -> KF : publish
```

**UB Box Grouping example** — group participants by UB system layer:

```
box "User Space" #dae8fc
  actor "Application" as APP
end box

box "Kernel: Auxiliary Driver" #dae8fc
  participant "UDMA" as UDMA
end box

box "Kernel: UB Core" #e1d5e7
  participant "UBASE" as UBASE
  queue "CMDQ" as CMDQ
end box

box "External: IMP / HW" #f5f5f5
  participant "IMP\n(firmware)" as IMP
  participant "HW\n(IO Die)" as HW
end box

APP -> UDMA : URMA API call
UDMA -> UBASE : ubase_cmd_send_inout()
UBASE -> CMDQ : enqueue
CMDQ -> IMP : doorbell
IMP -> HW : register access
HW --> IMP : result
IMP --> CMDQ : completion
CMDQ --> UBASE : callback
UBASE --> UDMA : return
UDMA --> APP : result
```

## Common Patterns

### API Request/Response Lifecycle

```
@startuml
title API Request/Response Lifecycle
autonumber

actor Client as C
participant "API Gateway" as GW #ffe6cc
participant "Auth Service" as AUTH #e1d5e7
participant "Business Service" as SVC #dae8fc
database "Database" as DB #d5e8d4

C -> GW : HTTP request + token
activate GW
GW -> AUTH ++ : validateToken(token)
AUTH --> GW -- : user context
alt token valid
  GW -> SVC ++ : processRequest()
  SVC -> DB ++ : query/insert
  DB --> SVC -- : result
  SVC --> GW -- : response
  GW --> C : 200 OK
else token invalid
  GW -[#f8cecc]->> C : 401 Unauthorized
end
deactivate GW

@enduml
```

### Error Handling Flow

```
@startuml
title Error Handling Flow
autonumber

participant "Caller" as CL
participant "Service" as SVC #dae8fc
participant "Retry Handler" as RTY #fff2cc
database "Database" as DB #d5e8d4

CL -> SVC ++ : request()
SVC -> DB ++ : query
alt query succeeds
  DB --> SVC -- : data
  SVC --> CL -- : success
else query fails
  DB --> SVC -- : exception
  SVC -> RTY ++ : scheduleRetry()
  RTY --> SVC -- : retryId
  SVC --> CL -- : 202 Accepted (pending)
  note right of SVC #f8cecc : error logged, retry queued
end

@enduml
```

### Async Event-Driven Flow

```
@startuml
title Async Event-Driven Flow
autonumber

participant "Producer" as P #dae8fc
queue "Event Bus" as EB #fff2cc
participant "Consumer A" as CA #d5e8d4
participant "Consumer B" as CB #d5e8d4

P -> EB : publish(event) <<async>>
activate EB
par
  EB ->> CA : deliver
  activate CA
  CA -> CA : process()
  deactivate CA
else
  EB ->> CB : deliver
  activate CB
  CB -> CB : process()
  deactivate CB
end
deactivate EB

note over P, EB : fire-and-forget\nproducer does not wait

@enduml
```
