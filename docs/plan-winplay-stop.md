# WinPlay stop experiment

1. Trace callers of the filter dispatcher in Blue.exe 9.1.3 and compare
   stop controls with pause, accepted suspend and both track commands.
2. Model a discard at an explicit boundary in an isolated guest only.
   Include the partial PCM block and verify the restart threshold.
3. Exercise positive and negative controls offline, then check local firmware.
