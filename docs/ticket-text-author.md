# Who last changed a ticket's text

Workbench records `text_edited_by` (the last actor to change the title, description, acceptance or labels) and
`text_edited_by_authenticated` (whether Workbench authenticated that actor). Bullpen starts a ticket without Kevin's tap
only when this marker shows the creator, authenticated.

Rule:

- On create, the marker is the creator and their authenticated flag.
- A change to title, description, acceptance or labels by an ordinary ticket edit sets the marker to its actor. The flag
  stays 1 only when the actor is the creator and was authenticated, and the flag was already 1 with the creator as
  author. Any other actor, or any unauthenticated change, leaves it 0 for good.
- Exception: the server's own project pause and resume change exactly the `paused-project` label and nothing else on the
  ticket. They do not change the marker. The same label changed by hand through an ordinary ticket edit clears it, as any
  label change does.
- Old tickets have a NULL marker, which means unknown, and Bullpen refuses them. A one-off startup step fills it with the creator only where the history shows the text and labels never changed.
- Scheduled tickets are created without a marker, so they also read as unknown and Bullpen refuses them.
