-- Rex reruns Claude after its own restart with a plain resume, so a session
-- cut off mid-work comes back idle. session-guard restores these instead and
-- has Claude go on only where a turn was cut off.
rex.set("resume.trust.claude", false)

rex.bind("cmd+[", "client.navigate.back")
rex.bind("cmd+]", "client.navigate.forward")
