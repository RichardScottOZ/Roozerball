
  What I checked: the 283 tests all pass (on Python 3.9, although the README says 3.11+). I also simulated 200 full
  computer-vs-computer matches. None crashed, but a full match doesn't play like Roozerball yet:

  • Players run out of steam: the tiredness (endurance) penalty keeps stacking and never resets. Average player speed
  falls from about 4.2 to 0.7, so the third period is nearly static.
  • Penalised players never come back: teams only ever shrink during a match.
  • Swoops are impossible: there were 0 in 200 matches. The combat code only looks for targets in the same square,
  but a swoop needs the target one ring below.
  • The computer never uses the banked track: nearly every move stays in the middle ring, so the downhill speed bonus
  is never used.
  • Home always attacks in brawls, which gives them the attacker bonuses every time.
  • Goals don't require the ball to be activated (one lap first), and one existing test checks for that wrong
  behaviour.
  • Scoring is low: 1.4 goals per match on average, and 33 of the 200 games ended 0-0.
  • The rules checklist overstates progress: it marks everything done, but about 10 rules have code that the game
  never calls (assault, man-to-man, packs, ball stealing, carrying injured players, 2-minute turns, and others).

  On the front ends: the Godot version can only be watched, not played. Its link to Python (passing temporary files
  back and forth) can lose commands or leave Python running after Godot closes. The three Pygame versions are mostly
  copy-paste of each other, and that copying spread the same bugs to all three (dragging to pan never works; the
  mouse wheel zooms twice per click).

  Suggested versions (full details in the doc):

   Version │ Theme
  ─────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────
   v0.2    │ Fix the gameplay bugs, add repeatable (seeded) dice, and add a test that simulates whole matches and
           │ catches problems like these
   v0.3    │ Move the computer player into its own module, teach it to use the banked track, add difficulty levels
           │ and a tool to tune scoring rates
   v0.4    │ Save/load, undo, replays, structured game events, decision-based turns instead of the current pop-up
           │ loops
   v0.5    │ Playable 3D: a direct pipe to Python instead of temp files, clicking on players, menus, visual fixes,
           │ Godot 4.5
   v0.6    │ Merge the Pygame versions into one with quality settings, switch to pygame-ce, browser build with
           │ pygbag, two players on one machine
   v0.7+   │ Season mode screens, sound, online play
