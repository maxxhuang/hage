# Remote agents, network A2A and outside chat channels

hage serves a loopback bridge for one person on one machine. These are out of scope:

- Remote agents and a network agent-to-agent server.
- Authenticated or remote access to `hage web` beyond loopback.
- Outside chat channels (for example Telegram or Slack) that carry session content.
- Subagents inside a session that hage creates by itself.

## Why this is out of scope

Each item sends session content, or a way to drive a session, past the machine of the person who
owns it. That needs an authentication and a threat model that hage does not have. A chat channel
also sends session content to an outside service.

## Prior requests

- #269: Agent messages
- #29: The hage web UI (remote access)
