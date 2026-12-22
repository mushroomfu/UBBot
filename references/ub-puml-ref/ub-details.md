# UB Diagram Details — Self-Check, Review Loop & Common Mistakes

> Load this file during Step 4 (self-check) and Step 5 (review loop) of the workflow. Contains the full self-check table, review loop edit guide, and complete common mistakes list.

## Full Self-Check Table

| Check | What to look for | Fix |
|-------|-----------------|-----|
| Missing `@startuml`/`@enduml` | Diagram won't render | Add both delimiters |
| Unbalanced `alt/else/end` or `loop/end` | Parse error | Ensure every `alt`, `loop`, `par`, `opt`, `break` has a matching `end` |
| `box` closed with `end` instead of `end box` | Parse error: "Cannot create group" | Change `end` to `end box` for every `box` grouping. Only `alt`/`loop`/`opt`/`par`/`break` use bare `end` |
| Participant used but not declared | Auto-created as generic, may lose type/color | Declare all participants explicitly at the top |
| Label text with `:` or `;` | May break parsing | Wrap in quotes: `Func "label:with:colons"` or rephrase |
| Overlapping message numbers | `autonumber` reset issues | Remove duplicate `autonumber` calls |
| Too many participants (>12) | Diagram becomes unreadable | Split into multiple diagrams or use `box` grouping |
| Messages going to undeclared aliases | Silent failure or wrong rendering | Verify every alias in messages matches a `participant ... as` declaration |
| **UB: participant order wrong** | UB layers should go left-to-right: APP → aux driver → UBASE → IMP/MAMI → HW | Reorder `participant` declarations to match UB call direction |
| **UB: async path missing** | CMDQ/DMA flows need both request and completion (EQ callback) paths | Add the EQ/JFC completion callback messages back to the driver |
| **UB: queue vs participant mismatch** | CMDQ, CtrlQ, EQ, JFS/JFC should use `queue` type, not `participant` | Change `participant` to `queue` for queue-like UB components |
| **UB: IMP vs MAMI confused** | IMP (firmware) uses CMDQ; MAMI (管控面) uses CtrlQ. Using wrong channel | Verify: firmware commands → CMDQ → IMP; management messages → CtrlQ → MAMI |
| **UB: too fine-grained** | Participants should be modules, not functions/files | Merge function-level participants into their parent module participant |
| **Chinese characters in PUML** | All PUML content (titles, labels, notes, dividers, box labels) must be English only | Replace Chinese terms with English equivalents (e.g., "管控面" → "Mgmt Plane", "固件" → "firmware") |
| **UB: CMDQ/CtrlQ outside UBASE box** | CMDQ and CtrlQ are internal components of UBASE, not standalone modules | Move CMDQ/CtrlQ inside the UBASE `box` group as `queue` type. See `references/ub-puml-ref/ubase-internal-queues.md` |
| **UB: CMDQ/CtrlQ using participant type** | CMDQ and CtrlQ are communication channels, not processing modules | Change `participant` to `queue` for CMDQ/CtrlQ declarations |

## Review Loop Edit Guide

| User request | PUML edit action |
|-------------|-----------------|
| Add a participant | Add `participant "Name" as ALIAS` at the top; insert messages in the right position |
| Remove a participant | Delete the declaration and all messages referencing the alias |
| Change a message | Edit the message line — update label, direction, or participants |
| Add a note | Insert `note over ALIAS : text` or `note left of ALIAS : text` |
| Reorder participants | Reorder the `participant` declarations — PUML lays out left-to-right by declaration order |
| Add error branch | Wrap section in `alt success / else failure ... end` |
| Change colors | Update `#color` on participant declaration |
| Add grouping/phase | Insert `== Phase Name ==` divider between message groups |
| Make it more detailed | Add `activate ALIAS` / `deactivate ALIAS` or `++`/`--` on messages; add notes |

## Full Common Mistakes Table

| Mistake | Fix |
|---------|-----|
| Missing `@startuml`/`@enduml` | Every diagram must start with `@startuml` and end with `@enduml` |
| Unbalanced group keywords | Every `alt`/`loop`/`par`/`opt`/`break` must have a matching `end` |
| `box` closed with `end` instead of `end box` | `box` groupings MUST close with `end box`, not bare `end`. Only `alt`/`loop`/`opt`/`par`/`break` use `end`. Using `end` for `box` causes "Cannot create group" parse error |
| Using reserved chars in labels (`:`, `;`) | Wrap label in quotes: `A -> B : "label: with colon"` |
| Participant alias mismatch | Every alias used in messages must be declared with `participant ... as ALIAS` |
| Too many participants | If >12, split into multiple diagrams or use `box` grouping |
| Not using `autonumber` | Always add `autonumber` for traceable message references |
| Flat diagram without dividers | Use `== Phase ==` to break into logical sections |
| Missing return messages | Always show returns with `-->` for completeness |
| Encoding errors in server render | Ensure `.puml` is UTF-8; the render script handles encoding |
| Server unreachable | Fall back to `.puml`-only output; suggest local JAR |
| **UB: not reading reference docs** | Always read the relevant `Documentation/ub/` RST file before diagramming a UB flow to ensure participant/module names and interaction order are correct |
| **UB: too fine-grained** | Diagrams should be at module granularity (UBASE, UNIC, UDMA, MAMI, IMP, HW). Don't create participants for individual functions or files within a module |
| **UB: confusing IMP and MAMI** | IMP = firmware, interacts via CMDQ (`ubase_cmd.c`). MAMI = 管控面, interacts via CtrlQ (`ubase_ctrlq.c`). Don't conflate them |
| **UB: wrong participant layer** | UB has strict layering: APP → aux driver → UBASE → IMP/MAMI → HW. Don't skip layers or place participants out of order |
| **UB: over-detailing HW** | HW = chip IO Die. Omit chip-internal processing details — show HW as a simple send/receive participant |
| **UB: mixing CMDQ and CtrlQ** | CMDQ is the UBASE↔IMP channel; CtrlQ is the UBASE↔MAMI channel. Don't conflate them in the same message label |
| **UB: missing EQ callback path** | When diagramming async operations (CMDQ, DMA), always show the EQ completion event callback path back to the driver |
| **UB: incomplete reset sequence** | The UB reset flow has 4 callbacks: reset_prepare → ELR (via MAMI) → reset_done → resource_enabled. Don't omit any |
| **Chinese in PUML content** | All PUML content must be English only — no Chinese characters in titles, participant names, message labels, notes, dividers, or box labels. Use English equivalents (e.g., "Mgmt Plane" not "管控面") |
| **UB: CMDQ/CtrlQ as standalone participants** | CMDQ and CtrlQ are internal components of UBASE. They MUST be inside the UBASE `box` group as `queue` type. Never declare them outside the box. See `references/ub-puml-ref/ubase-internal-queues.md` for the full constraint and examples |
| Using `skinparam ParticipantPadding`/`BoxPadding` | PlantUML emits deprecation warning. Use CSS `<style>` block with `diagram { ParticipantPadding 10; BoxPadding 10 }` instead |
| Attempting to open/read rendered image | The LLM cannot view images. Never use Read or any tool to open PNG/SVG output. Only report the file path as text |
