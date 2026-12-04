// OpenCode tells the commands it runs only its pid, so git's agent-trailers hook could not tell which session made a commit.
export const AgentSession = async () => ({
	"shell.env": async (input, output) => {
		if (input.sessionID !== undefined) {
			output.env.OPENCODE_SESSION_ID = input.sessionID;
		}
	},
});
