(* Motor control and protection, IEC 61131-3 Structured Text.
   Twin of src/smm/plc.py. Written for CODESYS / TIA Portal style runtimes.
   Call it from a cyclic task (e.g. T#100MS). *)
FUNCTION_BLOCK FB_MotorControl
VAR_INPUT
    xStart      : BOOL;            (* start request, rising edge *)
    xStop       : BOOL;            (* stop request *)
    xReset      : BOOL;            (* fault reset, rising edge *)
    xEStopOk    : BOOL;            (* normally-closed emergency stop circuit *)
    rSpeedRef   : REAL;            (* rpm *)
    rSpeed      : REAL;            (* rpm *)
    rCurrent    : REAL;            (* A *)
    rTemp       : REAL;            (* degC *)
    rVibration  : REAL;            (* mm/s RMS *)
END_VAR
VAR_OUTPUT
    xRun        : BOOL;            (* drive enable *)
    rSpeedOut   : REAL;            (* limited speed reference *)
    iState      : INT;             (* 0 idle, 1 starting, 2 running, 3 stopping, 4 fault *)
    iTrip       : INT;             (* 0 none, 1 e-stop, 2 current, 3 temp, 4 vibration, 5 timeout *)
END_VAR
VAR
    fbStartEdge : R_TRIG;
    fbResetEdge : R_TRIG;
    tonCurrent  : TON;
    tonTemp     : TON;
    tonVib      : TON;
    tonStart    : TON;
    iCause      : INT;
END_VAR
VAR CONSTANT
    CURRENT_TRIP     : REAL := 19.5;
    TEMPERATURE_TRIP : REAL := 100.0;
    VIBRATION_TRIP   : REAL := 4.5;
    NOMINAL_SPEED    : REAL := 1450.0;
END_VAR

fbStartEdge(CLK := xStart);
fbResetEdge(CLK := xReset);
rSpeedOut := LIMIT(0.0, rSpeedRef, NOMINAL_SPEED);

(* Protections. Overcurrent is masked while starting: inrush is normal. *)
tonCurrent(IN := (rCurrent > CURRENT_TRIP) AND (iState = 2), PT := T#10S);
tonTemp(IN := rTemp > TEMPERATURE_TRIP, PT := T#2S);
tonVib(IN := rVibration > VIBRATION_TRIP, PT := T#5S);
tonStart(IN := iState = 1, PT := T#15S);

iCause := 0;
IF NOT xEStopOk THEN
    iCause := 1;
ELSIF tonCurrent.Q THEN
    iCause := 2;
ELSIF tonTemp.Q THEN
    iCause := 3;
ELSIF tonVib.Q THEN
    iCause := 4;
ELSIF tonStart.Q THEN
    iCause := 5;
END_IF

IF iState = 4 THEN
    (* Latched fault: reset edge required, and the cause must be gone. *)
    IF fbResetEdge.Q AND (iCause = 0) THEN
        iState := 0;
        iTrip := 0;
    END_IF
ELSIF iCause <> 0 THEN
    iState := 4;
    iTrip := iCause;
ELSE
    CASE iState OF
        0:
            IF fbStartEdge.Q AND NOT xStop THEN
                iState := 1;
            END_IF
        1:
            IF xStop THEN
                iState := 3;
            ELSIF rSpeed >= 0.95 * rSpeedOut THEN
                iState := 2;
            END_IF
        2:
            IF xStop THEN
                iState := 3;
            END_IF
        3:
            IF rSpeed < 20.0 THEN
                iState := 0;
            END_IF
    END_CASE
END_IF

xRun := (iState = 1) OR (iState = 2);
END_FUNCTION_BLOCK
