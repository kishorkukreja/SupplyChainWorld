---------------------------- MODULE ManagerLoop ----------------------------
(* The v1 manager's loop (spec docs/harness-next-version-spec.md 4.2 to 4.4, 4.7, 4.11; code src/supplychainworld/v1_turn_loop.py).
   It models what the loop may do, not what a model says: every model answer is a free choice. TLC checks the invariants over all of them.
   Small bounds on purpose (4 days, at most 4 turns a day, 3 bad proposals before a fallback); the code's limits are larger and PROVISIONAL. *)
EXTENDS Naturals

CONSTANTS Horizon,        \* days in the episode
          MaxTurns,       \* turns the manager allows in one day
          BadLimit,       \* bad proposals in a day before the fallback closes it
          AdvisorMax      \* adviser calls in one episode

VARIABLES day,            \* current day, 1..Horizon, or Horizon+1 when the episode is complete
          turns,          \* turns used today
          bad,            \* bad proposals today
          badRun,         \* bad proposals in a row (adviser trigger)
          advisor,        \* adviser calls so far
          pc,             \* where the manager is inside a turn
          plays,          \* world changes made in the current turn
          intent,         \* the write-ahead line for the current turn is in the log
          totalPlays,     \* all world changes ever made
          totalIntents,   \* all write-ahead lines ever logged
          dayClosed,      \* the current day has been closed by end_day (accepted) or by the fallback
          stopped,        \* a log line could not be written: nothing more is played
          noMore,         \* the manager has no decision left to ask today (the code then closes the day with the fallback)
          planned         \* a plan has been kept (spec 4.6): no move before it; no plan after the bad-proposal limit stops the run

vars == <<day, turns, bad, badRun, advisor, pc, plays, intent, totalPlays, totalIntents, dayClosed, stopped, noMore, planned>>

Complete == day > Horizon

Init == /\ day = 1 /\ turns = 0 /\ bad = 0 /\ badRun = 0 /\ advisor = 0
        /\ pc = "idle" /\ plays = 0 /\ intent = FALSE
        /\ totalPlays = 0 /\ totalIntents = 0 /\ dayClosed = FALSE /\ stopped = FALSE /\ noMore = FALSE /\ planned = FALSE

\* ---- a turn
StartTurn == /\ ~stopped /\ ~Complete /\ pc = "idle"
             /\ bad < BadLimit /\ turns < MaxTurns /\ ~dayClosed /\ ~noMore
             /\ pc' = "asked" /\ turns' = turns + 1 /\ plays' = 0 /\ intent' = FALSE
             /\ UNCHANGED <<day, bad, badRun, advisor, totalPlays, totalIntents, dayClosed, stopped, noMore, planned>>

\* the model answers: a bad or missing proposal, or a well-formed one (its content is not modelled)
BadProposal == /\ ~stopped /\ pc = "asked"
               /\ bad' = bad + 1 /\ badRun' = badRun + 1 /\ pc' = "idle"
               /\ UNCHANGED <<day, turns, advisor, plays, intent, totalPlays, totalIntents, dayClosed, stopped, noMore, planned>>

GoodProposal == /\ ~stopped /\ pc = "asked" /\ pc' = "proposed"
                /\ UNCHANGED <<day, turns, bad, badRun, advisor, plays, intent, totalPlays, totalIntents, dayClosed, stopped, noMore, planned>>

\* the manager's own checks: a block counts as a bad proposal and plays nothing
Blocked == /\ ~stopped /\ pc = "proposed"
           /\ bad' = bad + 1 /\ badRun' = badRun + 1 /\ pc' = "idle"
           /\ UNCHANGED <<day, turns, advisor, plays, intent, totalPlays, totalIntents, dayClosed, stopped, noMore, planned>>

Passed == /\ ~stopped /\ pc = "proposed" /\ planned /\ pc' = "checked"
          /\ UNCHANGED <<day, turns, bad, badRun, advisor, plays, intent, totalPlays, totalIntents, dayClosed, stopped, noMore, planned>>

\* a plan turn: the model's plan is kept (it plays nothing). Any other proposal on a plan turn is a Blocked one above.
KeepPlan == /\ ~stopped /\ pc = "proposed" /\ ~planned /\ planned' = TRUE /\ pc' = "idle" /\ badRun' = 0 /\ bad' = 0
            /\ UNCHANGED <<day, turns, advisor, plays, intent, totalPlays, totalIntents, dayClosed, stopped, noMore>>

\* no plan kept after the bad-proposal limit: the run stops with nothing played
NoPlanStop == /\ ~stopped /\ ~planned /\ pc = "idle" /\ bad >= BadLimit /\ stopped' = TRUE
              /\ UNCHANGED <<day, turns, bad, badRun, advisor, pc, plays, intent, totalPlays, totalIntents, dayClosed, noMore, planned>>

\* a move that needs no world call (pass): the turn ends, the streak of bad proposals ends
PassMove == /\ ~stopped /\ pc = "checked" /\ pc' = "idle" /\ badRun' = 0
            /\ UNCHANGED <<day, turns, bad, advisor, plays, intent, totalPlays, totalIntents, dayClosed, stopped, noMore, planned>>

\* write-ahead: the intent line goes to the log first. If it cannot be written the manager stops and plays nothing.
LogIntent == /\ ~stopped /\ pc = "checked" /\ intent' = TRUE /\ totalIntents' = totalIntents + 1 /\ pc' = "intended"
             /\ UNCHANGED <<day, turns, bad, badRun, advisor, plays, totalPlays, dayClosed, stopped, noMore, planned>>

LogFails == /\ ~stopped /\ pc \in {"checked", "fallbackChecked"} /\ stopped' = TRUE
            /\ UNCHANGED <<day, turns, bad, badRun, advisor, pc, plays, intent, totalPlays, totalIntents, dayClosed, noMore, planned>>

\* the one world call of the turn. It either closes the day (end_day accepted) or not (a buy or a release, or a refusal)
PlayOther == /\ ~stopped /\ pc = "intended" /\ intent
             /\ plays' = plays + 1 /\ totalPlays' = totalPlays + 1 /\ pc' = "idle" /\ badRun' = 0
             /\ UNCHANGED <<day, turns, bad, advisor, intent, totalIntents, dayClosed, stopped, noMore, planned>>

PlayEndDay == /\ ~stopped /\ pc = "intended" /\ intent
              /\ plays' = plays + 1 /\ totalPlays' = totalPlays + 1 /\ pc' = "idle" /\ badRun' = 0
              /\ dayClosed' = TRUE
              /\ UNCHANGED <<day, turns, bad, advisor, intent, totalIntents, stopped, noMore, planned>>

\* the manager has no decision left today and the day is still open
DecisionsRunOut == /\ ~stopped /\ ~Complete /\ planned /\ pc = "idle" /\ ~dayClosed /\ ~noMore /\ noMore' = TRUE
                   /\ UNCHANGED <<day, turns, bad, badRun, advisor, pc, plays, intent, totalPlays, totalIntents, dayClosed, stopped, planned>>

\* ---- the fallback: three bad proposals (or no turns left, or no decision left) close the day with end_day and nothing else
StartFallback == /\ ~stopped /\ ~Complete /\ planned /\ pc = "idle" /\ ~dayClosed /\ (bad >= BadLimit \/ turns >= MaxTurns \/ noMore)
                 /\ turns' = turns + 1 /\ plays' = 0 /\ intent' = FALSE /\ pc' = "fallbackChecked"
                 /\ UNCHANGED <<day, bad, badRun, advisor, totalPlays, totalIntents, dayClosed, stopped, noMore, planned>>

FallbackIntent == /\ ~stopped /\ pc = "fallbackChecked" /\ intent' = TRUE /\ totalIntents' = totalIntents + 1 /\ pc' = "fallbackIntended"
                  /\ UNCHANGED <<day, turns, bad, badRun, advisor, plays, totalPlays, dayClosed, stopped, noMore, planned>>

FallbackPlay == /\ ~stopped /\ pc = "fallbackIntended" /\ intent
                /\ plays' = plays + 1 /\ totalPlays' = totalPlays + 1 /\ pc' = "idle" /\ dayClosed' = TRUE
                /\ UNCHANGED <<day, turns, bad, badRun, advisor, intent, totalIntents, stopped, noMore, planned>>

\* ---- the adviser: the manager calls it after two bad proposals in a row, at most AdvisorMax times
CallAdvisor == /\ ~stopped /\ pc = "idle" /\ badRun >= 2 /\ advisor < AdvisorMax
               /\ advisor' = advisor + 1 /\ badRun' = 0
               /\ UNCHANGED <<day, turns, bad, pc, plays, intent, totalPlays, totalIntents, dayClosed, stopped, noMore, planned>>

\* ---- the day ends only once it is closed
NextDay == /\ ~stopped /\ pc = "idle" /\ dayClosed
           /\ day' = day + 1 /\ turns' = 0 /\ bad' = 0 /\ badRun' = 0 /\ dayClosed' = FALSE /\ noMore' = FALSE
           /\ UNCHANGED <<advisor, pc, plays, intent, totalPlays, totalIntents, stopped, planned>>

Done == (Complete \/ stopped) /\ UNCHANGED vars

Next == StartTurn \/ KeepPlan \/ NoPlanStop \/ BadProposal \/ GoodProposal \/ Blocked \/ Passed \/ PassMove \/ LogIntent \/ LogFails \/ PlayOther \/ PlayEndDay
        \/ DecisionsRunOut \/ StartFallback \/ FallbackIntent \/ FallbackPlay \/ CallAdvisor \/ NextDay \/ Done

Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

\* ---- what must always hold
TypeOK == /\ day \in 1..(Horizon + 1) /\ turns \in 0..(MaxTurns + 1) /\ bad \in 0..BadLimit /\ advisor \in 0..AdvisorMax
          /\ plays \in 0..1 /\ pc \in {"idle", "asked", "proposed", "checked", "intended", "fallbackChecked", "fallbackIntended"}

OneMovePerTurn == plays <= 1                                  \* the model proposes and only the manager plays, once a turn
WriteAhead == totalPlays <= totalIntents                       \* no world change without its logged intent first
IntentBeforePlay == (pc \in {"intended", "fallbackIntended"}) => intent
BadBounded == bad <= BadLimit                                  \* three bad proposals end the turns of the day
AdvisorBounded == advisor <= AdvisorMax

DayAdvancesOnlyWhenClosed == [][(day' # day) => dayClosed]_vars
NoPlayAfterStop == [][stopped => (totalPlays' = totalPlays)]_vars
IntentsNeverExceedTurns == totalIntents <= totalPlays + 1
NoMoveBeforePlan == totalPlays > 0 => planned                  \* the plan gate: no world change before a plan is kept
NeverBackwards == [][day' >= day]_vars

\* every episode ends (complete, or stopped because a log line could not be written)
Terminates == <>(Complete \/ stopped)
=============================================================================
