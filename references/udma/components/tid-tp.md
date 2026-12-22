# UDMA Component: TID And TP

TID tracks token identity and SVA binding. TP tracks transport path identity and control-queue operations.

## TID

- Supports kernel and user modes.
- Uses xarray-like ownership for SVA bind/unbind state.
- Has token ID limits and shift semantics in the existing knowledge docs.

## TP

- Tracks TPID and TPN.
- Supports MAMI and UB/UBOE modes.
- Covers RM, UM, RC, and CTP transport behavior.
- Uses CtrlQ operations that must retain status and diagnostics.

## Required Coverage

- TID allocate/free and bind/unbind
- TP create/modify/destroy
- invalid mode and invalid state handling
- CtrlQ failure propagation

## Review Focus

TID/TP changes need identity consistency checks. Silent reuse of IDs or loss of CtrlQ status is a blocker for live promotion.
