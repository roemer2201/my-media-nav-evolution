# Bluetooth latency experiment

1. Trace the 9.1.3 Blue.exe AVRCP play, pause and track commands to
   the outgoing request. Distinguish control from audio callbacks.
2. Connect a synthetic peer, timestamp its responses and exercise WinPlay
   with regular PCM and interruptions. Compare the original with BT5 and,
   if supported, a three-block lab variant.
3. Test the timing model without firmware and check the actual MIPS paths
   with the local firmware. Distinguish simulated from measured delays.
   No pairing, device writes, key handling or firmware distribution.
