// Blocks until the Mac's displays are awake again (CGDisplayIsAsleep false on the main display),
// after first seeing them asleep. Prints the wake time. usage: waitwake [--status]
import CoreGraphics
import Foundation
func asleep() -> Bool { CGDisplayIsAsleep(CGMainDisplayID()) != 0 }
if CommandLine.arguments.contains("--status") { print(asleep() ? "asleep" : "awake"); exit(0) }
var seenAsleep = false
while true {
    let a = asleep()
    if a { seenAsleep = true }
    if seenAsleep && !a { print("awake"); fflush(stdout); exit(0) }
    usleep(50_000)
}
