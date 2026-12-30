# Session-only USB writes

1. Keep input images open read-only and use one private view per guest disk.
2. Handle bounded WRITE(10) data stages, resets and counters per device.
3. Test read-back, failure, isolation and real CE writes in the lab.
   Observe LG startup separately from any update or test application.
