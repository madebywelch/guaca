# The workspace

What the operator sees, and the decisions the webview makes on its own. The
runtime half is in `ARCHITECTURE.md`; `src/lib/transcript.ts` is the file to
read first.

## A channel names nobody, and that is not a missing feature

It has two participants: the agent it is named after, at the top of the pane,
and the person reading it. A name and a clock over every message is two lines of
chrome carrying one fact, and four replies written inside the same minute drew
four of them. The portrait says which agent and the side of the column says
whether the words are yours. `named` on `MessageItem` is where the two views
part: a channel passes `false`, and the pair's own thread takes the default,
because there both participants are agents and neither is the reader. The clock
went with them: it is a hover on the row, and `transcriptRows` draws one line
where the silence ran past half an hour, which is the only place a time ever
changed what the operator understood. That line also ends whatever burst was
open, because two exchanges three hours apart are two things that happened.

What a channel folds and what it must never fold is in *A channel says an
exchange happened; the pair's thread is what it said*, in `ARCHITECTURE.md`.

## A transcript reads as a conversation: who said what, on two edges

A channel is a conversation between a person and agents, so it is drawn as one.
An audit counted eight different left edges for text within 106 pixels of each
other: a time gutter, a face lane, vertical rules, footnote numbers and the
text beside each. The brief, result, hand-off, question, and error boxes start
at `--column-inset`. `--column-face` reserves the face lane in an agent's turn.

**An agent's turn is its face, name and time on one line.** `.msg__head` is the
face at `xs`, the name in the strong interface role and the time in meta, and
the body sits under it on the name's edge (`.msg__body`, indented by
`--column-face`). A second message by the same author inside four minutes is
the same turn continuing, so it has no head. There is no time gutter and no
vertical rule: a turn's time belongs beside the name it qualifies.
The log fades its top edge over `--space-6`, the length its first turn starts
below the tabs, so a turn scrolled under the tabs fades out instead of being
cut by their rule.

**The person's turn is a deep green bubble on the right edge.** `.msg__bubble`
is pushed to the right of the column and filled in `--bubble`, a dark forest
green solved per surface in `lib/theme.ts` under every theme, with white
`--on-bubble` text at 7 to 1 or better and the card corner. It rebinds the
text, muted, faint, system, rule and sunken tokens to tints of that pair, so a
link, a code chip or a folded brief inside it is drawn on the green rather
than on the page. The person's text has equal padding on both sides.
It has no head: the bubble is the one shape on the page that is yours, and its
article is named "You" with the time for a screen reader. A long one is
clamped to three lines with Show all under it: the person already knows what
they asked, and an audit found a 150px brief was the heaviest thing on screen
when the result landed. The clamp is measured, not guessed from a character
count, so Show all appears exactly when lines are hidden.

**A conversation's result is a card.** Once the host no longer lists the run,
the last thing its agent said to the person (text or files, never a failure
notice) is drawn by `ResultItem` on `--raised` with a ring and `--lift-1`,
under the agent's face, name and time, and named "Result from" that agent for a
screen reader. Lines the agent said on the way, such as "I asked them both.",
stay plain, so the result is the one raised thing in the column. The words are
the agent's, drawn by the same Markdown; only the frame is ours. Which row is
the result is decided by `withResults` in `lib/transcript.ts` from the
transcript and the host's running list, so it agrees with the outcome's note
without asking for it.

**Tool steps are one quiet line.** See the next section. **A delegated brief
has a task map.** The map uses the recorded run, not the latest conversation
message. The host reads its original envelopes across the participating
agents. The map stays pinned above that conversation while the task runs.
The task with the soonest-due question opens automatically; a
person can fold it and open another. Three direct colleagues appear first,
with questions before ongoing work and finished replies last. The map uses
at most three tenths of the pane, so the transcript under it keeps at least two
fifths of the window at 1280 by 820 and 900 by 700. Each visible branch fits in full; open any
remaining branches from the one colleagues control. The map uses the width beside the roster,
leaving the transcript in its reading column. At 740 pixels of pane width
the brief sits above the lead on the left, with connectors branching to
colleagues on the right. Below that they stack, and finished replies in the
live map take one line. The branches take priority if space is tight. From an empty composer,
Tab goes to the visible branch question when the agent has not asked one
directly; a number picks an answer. Escape focuses the soonest-due question
where the conversation draws it, on its branch or its card, and stays there
when it already has it, so Escape then 1 answers. Only a question the open
conversation does not draw opens the Questions tray. A colleague's own hand-off is
a named link. A colleague's recorded reply opens as a message and stays
open if the task finishes while it is being read. The finished map folds immediately
above that result into one quiet line: who handed to whom, how long it took, and
a one-line gist of the newest reply, with the status and count in its accessible
name. Where the Collaboration pane fits, the line opens the pane; where it does
not, the line unfolds the map in place. When no result was delivered, the line
says the hand-off ended or failed instead. The pane's Changes come from the
tool calls each turn recorded, a memory rewrite or a document written with what
it replaced, so they stay after the turn ends and after a reload. A map that could not refresh keeps its last recorded view and
offers a retry rather than calling a progress note the result. A task too
large to draw still keeps the host's recorded result in the transcript.

The older hand-off record still covers exchanges not rooted in an operator's
brief and conversations with an older host. `HandoffRow` draws each
colleague's face and name, the question in the interface role, a status word
with elapsed time (asked, working, writing, waiting its turn, waiting for you,
or answered in), and the answer at reading size when it lands. The words come
from `lib/handoff.ts`, pure functions over the burst `lib/transcript.ts`
folds. The card is live while the host lists the run as running and a
colleague still owes an answer; after that it folds to one line, such as
"Asked Researcher and Analyst, both answered", with the time from the first
question to the last answer, and opens again on a press. When the run has a
result, that line moves from where the question was asked to directly above
the result card, so the record of who was asked and who answered sits on what
they produced instead of folding away under the brief. Which rows are open is
kept by `ChannelView`, so reading a pair's thread and coming back does not
fold the card under the button that opened it. A colleague who wrote without
being asked is a line naming them, which opens the pair's thread in one press.

While a colleague named on a live card is writing, the card says "writing" and
the separate "Message from" line is not drawn: one place says what that
colleague is doing.

## A turn's own work is a footnote, not a line per call

**Appearance can show live reasoning and tool calls in chat.** The setting is
`showReasoning`, off by default and stored with the other local preferences.
When enabled, `TurnWork` draws the model's published thinking between individual
calls in arrival order. Thinking starts expanded; a call names its tool and
state immediately, and opens onto its arguments and outcome. The footer keeps
the working indicator and Stop button. The compact presentation described below
remains the default.

The live view follows the transcript only while the operator is at its end.
Reasoning still lasts only for the current attempt; finishing or retrying drops
it, and completed tool calls remain in the recorded message. Enabling this view
does not request extra reasoning from a provider that publishes none.


The third thing in a channel, after the operator's conversation and the peer
traffic. It had the least design and by volume it was the most of it: a turn may
make two dozen tool calls, because the round limit is twenty-four and a browsing
turn legitimately spends most of it, and every one of those was a line reading
`Chef used browse`. That is the same burial peer traffic was collapsed to fix,
arriving from the other direction, and it sat between the operator's question
and the answer to it.

So a run of calls is a footnote: one quiet line under the passage it belongs
to. With one kind of work it is that item; with more it folds to "N steps:" and
the kinds, with a chevron, and opens onto one item per kind and the calls
underneath. A failure's reason and a credential used stay on the folded line,
because those are the parts somebody may act on. `lib/trail.ts` holds the rules as pure functions over a list, the way
`lib/rail.ts` does for the rail, so what folds can be read and tested without a
DOM; the footnote is a second drawing of those rules, not a second set.

A footnote rather than a row of chips, and the difference is the page. A chip is
a box, and a box between two paragraphs is a third voice in the transcript: the
operator's conversation, the agent's answer, and the tools, all drawn as things
of the same size. Ledger's page separates them the way a printed page does —
what somebody said is set as a passage; what the turn *did* is apparatus, set in
the machine texture at the floor of the ladder, and under the passage it
belongs to. Nothing is lost, and nothing has to be clicked to be skipped.

Peer traffic the agent did not ask for is the same object: a burst becomes one
note quoting the first thing said in the exchange, so a reader can tell whether
opening the thread is worth it. A hand-off the agent started is the card above.
`lib/transcript.ts` still decides what folds and what does not.

Grouped by tool across the run rather than only where calls are adjacent. The
order a model happens to interleave `browse` and `run_command` in is not
something anybody asked about; "4 steps on cnn.com, ran 2 commands" is. A
plugin's calls group by the server rather than the tool, because a plugin is a
place in the sense the browser is one: `drive_read_file` and `gmail_search` are
two things one turn did at Google, and by tool they draw as two chips that say
Google twice and the work once.

**Two things never fold, and they are the two the row exists to be right
about.** A call the runtime refused or that failed keeps its own chip with its
reason on it, for the reason a refused send never joins a burst: it is the
runtime stopping something rather than something happening. And a command that
spent one of the operator's credentials keeps its own chip with the credential
named on it, because that is their audit trail for their own tokens and it is
not a thing to put behind a click. The value is not there and there is no field
it could arrive in; the name and the variable are, which is what tells two
tokens apart. `readSpent` mirrors `credentials_named_in` in `runtime/mod.rs` and
the two have to agree: `lib/trail.test.ts` holds this side to that wording, so
a change there is noticed here rather than quietly costing the operator the
trail.

**One call still says exactly what it was.** `Opened cnn.com` and `Ran a
command` are what the operator wanted to know; `used browse` is the name of a
function in a file they do not have. A count only replaces that where there are
several of a kind, and it names what it can even then: a browsing turn that
stayed on one site says which site, for the reason a burst draws one chip per
peer rather than "5 messages with 2 agents".

**Every tool the runtime offers has a phrase, and the wire name is on the row.**
`Used ask_operator` was the last kind of row that had none: a function name from
a file the operator does not have, on the page they read most. So `describe` in
`lib/trail.ts` names each one as the thing that happened — `Asked you`,
`Left a decision for you`, `Read the settings` — and `trail.test.ts` reads the
tool constants out of `llm/tools.rs` and fails when one is missing, which is
what keeps the two lists in step. Nothing is hidden by the change: the name a
model calls the tool by stays on `Step.tool`, and the row a note opens onto
puts it in its `title`, where a bug report finds it.

A plugin's tool has no phrase, because nothing here can know what somebody
else's tool does. Its wire name becomes words instead — `gmail_search` draws as
`Used Gmail search at Google` — and the server's own name stays in front of the
call, which is the half the runtime prefixed on for exactly this. `at` rather
than `on`, because a server is where the work went and `Turn on on
home_assistant` is what `on` costs.

**And a call that did not happen is not written in the past tense.** The title
is the successful phrasing, which is right for a call that finished and is the
opposite of what happened on one that failed: the chip read `Scheduled Morning
market note` above a wash saying it did not, with the reason under it, so the
words claimed the work the row was apologizing for. `attempt` in `lib/trail.ts`
reads the same work as an attempt — `Tried to schedule Morning market note` —
from a table of the verbs `describe` writes. The table is explicit because
English will not conjugate backwards: `Ran` is not `ran` with a suffix, and a
rule that stripped `ed` would turn `Used` into `us`. A verb missing from it is
left whole behind a colon, which is clumsy and never wrong.

**A plugin call is drawn as the server and the tool, not as the name a model
calls it by.** The runtime prefixes the plugin onto the tool so that whatever
draws the call can say where the work went, and that name is a wire name: `Used
google__gmail_search`, beside the runtime's own summary of it reading `Google ·
gmail_search`, is one row saying one thing twice and once in a spelling nobody
reads. The chip says `Used gmail_search on Google` and the summary is treated
as the echo it is. What the tool *does* is still never guessed at: a group's
plugins are connected after this build shipped, so the server's own name for it
is the whole of what can be said about it. The eight are spelled the way their
vendors spell them in `lib/plugins.ts`, beside their marks, because a
transcript is the one place that draws a plugin with no row under it to read a
name off; a server the operator added is called what they called it, which is
what `PluginKind::label` falls back to for the same reason.

**What came back is on the chip in two cases and no others.** Most of these
summaries are the line above read back in the runtime's words: `browse` answers
`read in the browser`, `update_memory` answers with a character count printed
directly over the characters. Nine of those turned a row into a paragraph of
gray monospace. So the summary earns its place when the call went wrong, or when
the call has nothing else to show and the summary is the whole of what came
back: `2 agents: Chef, Scribe` is the answer to a directory lookup, not a
restatement of it. Everything else is one click away, where an exit code is
worth reading and a byte count can be ignored in peace.

**A chip that opens nothing is not a button.** A directory lookup is one call
whose whole content is the sentence already on it. A control that does nothing
is one the operator stops trusting the rest of. A memory that was cleared is the
one call with no content and something to say anyway: what was thrown away is
the whole of what happened, so it opens on that.

**The two things worth a longer look share one slot.** The working the model
has published and the chips for what it has done are both disclosures on that
line, and they open into the same bounded panel above it rather than stacking.
Stacked, the transcript gives up twice the height for a question asked once and
the composer moves twice. `styles.test.ts` holds the two to one bound, because
they are one place on screen that draws two things.

**A memory rewrite opens as a diff, because the call is always the whole page.**
`update_memory` replaces the file rather than appending to it, which is the right
interface for an agent — it has to reconcile what it believed against what it
just learned — and the wrong one for whoever reads the result. Opening a rewrite
used to show a page of markdown, and "what did it decide to remember this time"
meant holding two near-identical pages in your head. So the call carries what it
overwrote, and `lib/diff.ts` draws the lines between the two.

That previous version is recorded by the runtime at the moment of the write and
cannot be worked out later by anybody. The same memory is written from an
agent's wall and from every thread it holds, and the operator can edit it by
hand from the agent's panel, so a previous version recovered from the transcript
this call happens to sit in is wrong exactly when something interesting
happened. It is on the call rather than in its arguments because the arguments
are the model's own JSON, verbatim, and a reader has to be able to tell what the
model asked for from what the runtime found. Calls recorded before any of this
have nothing to compare against and draw as they always did.

Every unchanged line is kept, unlike a patch. A page is short enough to show
whole, and an operator opening this has a second question the changed lines
alone do not answer: not only what the agent changed its mind about, but what it
now believes. The marker in the gutter is a character rather than only a color,
because red and green either side of a line are the one distinction a reader may
not have, and because it is what makes a diff copied out of the window still
read as one. How much moved is said in words, in the place the runtime's own
summary would have gone — that summary is a character count printed directly
above the characters it counts.

Nobody is named on any of it. There is exactly one agent whose own work this can
be, its portrait and name are at the top of the pane, and the rows this replaced
put that name in front of every line. Same argument as *A channel names nobody*
above, applied to the last place it had not reached.

**A chip is never cut to make room for what came back.** Both are on the same
line and only one of them yields, which is not the rule flex applies by
default: it shrinks in proportion to what each item asked for, so a refused
call whose reason ran to a paragraph asked for twenty times what its label did
and took the row on the way to being clipped itself. The chip drew `U… the
operator did not allow it. Nothing ran…`, which is one character about which
call went wrong. A weighting is the near-miss worth
naming and not the fix: at a hundred to one the label still gave up its last
letter, because proportional is proportional however lopsided. So the label
does not shrink at all, the answer takes whatever is left on the default every
flex item has, and the chip clips anything that still will not fit.
`styles.test.ts` holds it, because no DOM assertion sees a layout.

**A refusal opens onto its reason.** It is written to be acted on and it runs
to a paragraph, so the copy on the chip is a summary of something rather than
the thing itself, and it is drawn where a command is drawn: whole, wrapped, and
scrolled if it is long. Only where the call has nothing else to show — somebody
opening a failed `run_command` came for the command. Open, the chip stops
repeating the first line of what is directly underneath it.

**A refusal is read in the operator's words, and the agent's are one click
away.** Every one of them is written for the model that earned it: ``send_message
needs a non-empty `to` list``, ``schedule needs `repeat` or `every_secs` to keep
doing it``. That is right where it is read — a model handed a sentence it cannot
parse retries into the same wall, and every one of them carries the way forward
for exactly that reason — and wrong in the one place a person meets it, which is
the trail, at the moment their agent misbehaved. A paragraph of parameter names
there reads as a stack trace in the row that is meant to sound like a colleague.
So `lib/refusal.ts` holds one sentence per refusal it knows, about what did not
happen rather than about what was mistyped, and the runtime's own text is kept
beside it: the chip and the opened row draw the sentence, and `What the agent
was told` opens onto the original, next to the arguments it was about. The
runtime's words do not change — they are what the model is told — what changes
is which of the two a person reads first. A refusal nobody has translated is
drawn exactly as it was written, which is the honest answer for a build newer
than this one: a sentence invented for an unknown failure describes the wrong
failure. The table carries the runtime's own text beside each sentence, and
`refusal.test.ts` looks for all of it in `guard.rs`, `errand.rs`,
`runtime/mod.rs` and `llm/tools.rs`, so a reword on that side fails a test rather
than quietly putting machine text in front of somebody again.

**The same chips are drawn while the turn is still making them**, above the
composer rather than in the transcript, from `trail` in the store rather than
from a message. Same rules, same file, same fold, and the same value: the
runtime reports a finished call as the whole part the message will carry, so a
memory rewrite opens as the diff above while the turn is still running and not
only once it has ended. A ten-minute turn is otherwise ten minutes of a
pulsing avatar and a line of prose, and the transcript cannot help, because the
record it draws this from does not exist until the turn ends. It goes when the
turn does. *A turn's own work is watched while it happens* in
`docs/ARCHITECTURE.md` is why it is safe for it to be there at all.

**Behind a count, though, and not in front of one.** Open, the live copy is the
whole record of a long turn stacked between the transcript and the composer:
seven kinds of work wrapped across four rows of gray monospace, reflowing every
time a call comes back, with the box the operator is typing into moving
underneath it. That is the shape a channel was collapsed to get away from,
rebuilt in the one place nobody was looking at it. What it answers — "is this
doing something sensible" — is a question asked a few times in ten minutes, not
continuously, and the answer is permanent a minute later in the transcript. So
the line carries `12 steps`, and the chips are one click behind it.

Two things stay in front of the click, and each is on the line for a reason the
count cannot cover. **A failure is counted separately and says so**, because it
is the one part of the trail the operator may have to act on and a number that
folded it in would report a turn that refused half its work as a turn that did
it. **A credential is named**, not counted, for the reason it never joins a fold
anywhere: it is the operator's audit trail for their own tokens. The value is
not there and there is no field it could arrive in.

**A call that has not come back is not a chip.** It has no outcome to draw one
from, and it is not counted either: it is what the line itself is for.
`Running a command · 1m 14s`, in the present tense, because a command still
running is not a command that ran. That line is the one place `describe`'s
vocabulary is not reused, and `callInFlight` is deliberately coarser than it.
What is worth knowing while a call is in flight is which machine has not
answered yet.

It has to have been in flight for a second first. A `directory` lookup answers
in milliseconds, and a line that flashed its name for each of them would put
back the flicker the sentence rule in `lib/reasoning.ts` takes out. What the
line is for is the wait an operator notices, so a call has to become one before
it earns the line.

## The details page is the agent's, and starts with its profile

Every tab of an agent's page except Conversation draws one page,
`AgentPanel.tsx`, scrolled to the section the tab names. It was the inspector,
a panel beside the transcript, until the window became one column; *An agent's
page is tabs, and opens on its conversation* has the tabs. What follows is what
the page itself holds.

It opened on "Routines", under a gear and two typed arrows, and
nothing in it said whose routines. Every section in it is something one agent
carries, so the agent heads it: its face, its name, the group it is in and what
answers for it, and one Edit that opens the profile dialog the gear used to.
The gear said nothing about what it opened and sat beside the arrow that closes
the panel; two glyphs a few pixels apart, one of which loses your place.

Ledger sets that head as a ledger's first page: *The agent*, the name in the
title role, the group and the model in the machine texture, the creature on a
plate of its own, what it is doing now, and then a table of the one fact that
is read constantly: the model. It was a row of four things beside a 44-pixel
portrait, which is a contact card. The browser and the computer were rows of
that table too, and they were the same two things the screens below already
say. A place is granted, watched and taken back, so it lives where its switch
is, under Now, and the table keeps only what has no control at all. The skills
the agent can read are listed under the table, which is where the Skills tab
lands.

The table is short on purpose. Ledger's mockup also counts the working notes
there, and this app has no count to give it without a second IPC read of a list
the section below has already fetched; the section says it instead. The
mockup's "Today" is the same shape of problem: the runtime counts a session, not
a day, and a per-agent spend is not a number this app has.

The line under the name is `runsOn` in `lib/profile.ts`, which resolves the
model the way a turn does, agent over group over app, and draws an inherited one
a shade lighter. That shade is the point: across a group of agents, which ones
answered for themselves is otherwise a dialog each. It reads the subscription
field under a ChatGPT group and the key's under an endpoint, never the other,
because the two providers share no model names and a slug kept for one drawn
under the other is a lie about what is running. A Claude subscription chooses
nothing and is named rather than given a model.

The name in the profile is not a heading. The page's header above the tabs
already heads the page with the same name and the aside is labeled with it, so
a second heading was the same agent announced twice to a screen reader and
found twice by anything that looks a heading up by name.

Every section under it is one shape, `.detail`: a title, at most one control
beside it, and one line when it is empty. The title is set as a ledger labels a
column — tracked capitals in the machine texture at the floor of the ladder —
and the control beside it is the row's value, so a section reads as a line of a
table rather than as a paragraph heading. Four sections had framed themselves
and no two agreed on the gap under a title. What a store is for is on its
heading's tooltip rather than in a paragraph under every empty one: memory's
three sentences about `update_memory` were read on every new agent and never
again needed, and the rule is that controls name what they act on and
explanation is read when somebody wonders. Read mode draws the memory as text;
a bordered monospace box with nothing in it read as a disabled field.

The marks in the panel's controls, and the channel header's, are drawn by
`Icon` in the stroke the footer set. `«`, `»`, `‹`, `⚙` and `⋯` were typed
characters at whatever weight and baseline the font gave each, so no two
controls sat the same in their buttons. The three dots are filled rather than
stroked, because at the stroke's width a dot is a speck and the one glyph that
stands for everything else has to be found before it can be pressed.

## An agent's memory is in the panel, and never quietly overwritten

The transcript above says what an agent changed about itself. What it currently
believes is a different question, and it used to be answered two thirds of the
way down the profile dialog, behind a right click. That put the one thing about
an agent that changes on its own behind a modal opened to change the things that
do not: the name, the look, the instructions. Memory is the opposite shape. It
is read constantly, written rarely by hand, and rewritten by the agent itself in
the middle of a turn. So it moved to the agent's page, where the Memory tab lands
on it with the working notes above it: the two halves of what an agent carries
between conversations, read against each other.

The stored page is shown as text, with Edit opening the textarea. The textarea
shows the markdown characters the agent will actually be shown. Save and Cancel
close it and return to the stored page.

**A read never replaces what the operator is in the middle of typing.** The
whole reason the panel refreshes is `MemoryChanged`, which is the agent
rewriting the file mid-turn, and the operator is most likely to be editing it
exactly then. So a version that lands under a draft is held to one side rather
than applied, the panel says it happened, and the two ways out are already on
screen: Save keeps what you wrote, Cancel takes what the agent wrote. `arrived`
is where that decision is made and it is made against what is held at the moment
the read lands, not what was held when it started. A draft typed back to what is
on disk is not a draft, and holding it as one would leave the panel sitting on a
page the agent has since replaced.

**Only the runtime's own write emits the event.** The operator's edit comes back
from `set_agent_memory` as what was actually stored, so the panel that made it
already has the answer and an event there is a refetch to learn what the reply
just said. What comes back is also what goes on screen, not what was typed:
`Workspace::write` trims and cuts at `MAX_MEMORY`, and leaving the typed version
up would show an operator a page their agent is never going to be given. A cut
is said out loud; a trim is not, because a trim on every save that ended in a
newline is crying wolf.

**How full it is, is said only near the cap.** A running character count under
every agent's memory is a number nobody reads. Past the cap the end is not
stored, and an agent at the cap has already started throwing things away to make
room, which are the two states worth a glance.

The number here mirrors `MAX_MEMORY`, and `Memory.test.tsx` reads the Rust and
compares, the way `ipc.contract.test.ts` does across the same seam. It was
written as advisory in the way `LIMITS` is advisory, on the reasoning that the
runtime is what actually cuts and the read-back is what the operator is shown,
so a drifted mirror cannot cost anybody their text. True, and not the failure
that happened. The runtime went to 16,000 and the panel stayed at 4,000, and a
5,003-character memory drew *1,003 characters over. The end is cut on save.*
about a page the runtime was storing whole. A warning is read as a fact about
what is going to happen, so an operator believing that one edits down a memory
that was never in danger. Both sides compiled, both suites passed, and the only
symptom was a sentence on screen that was not true. The number is only worth
drawing while it is the runtime's number.

## An agent's notebook is everything else it keeps, and only its index is read

Memory is bounded because every turn pays for it, and what an agent wanted to
keep beyond that page had nowhere to go: a tracker, a log of what was tried, a
customer's history, a draft. Hermes gives its agent the host's file tools; the
useful half of that is the space, not the host. So each agent has a notebook
(`notebook.rs`): a private folder it shapes itself, with folders up to four
deep, text files up to 64,000 characters, two hundred of them at most.

Only the list of files is in the prompt, and only once there is one, so an
agent that never uses it pays nothing. A file is read with `notebook` when the
turn needs it, which keeps the property memory was built around: the prompt is
small and the agent decides what matters. `append` exists because a log should
never need reading before it is added to.

Four stores, each answering one question: memory is what an agent needs every
turn, working notes are where its work stands, the notebook is anything longer
it wants to come back to, and a skill is how its group does something. Nothing
in a notebook expires, because unlike a working note it is something the agent
chose to keep; the tool says what a stale file costs. The operator reads it
under the Notebook tab and may delete a file, and nothing else, for the reason working
notes are read-only there. A path is plain names inside the agent's own folder,
checked for links on the way, and the folder goes when the agent is purged.

## An agent's memory is what it knows, and its working notes are what it is doing

Two stores, because one cannot have both lifetimes.

Given only memory, an agent puts its progress in it, and it is right to: memory
is the only thing that survives the turn, and the alternative to writing down
what it is waiting on is forgetting it. What that costs is that a page rewritten
every turn is a page where copying a stale section forward is cheaper than
deciding it is stale, so the ratchet turns one way. Sixteen of one operator's
twenty-three agents had a *Waiting on* or *Status* heading, a fifth of every
memory file was task state that had stopped being true, and several agents had
invented headings called *Working notes* and *Working memory* inside the one
file they had. The distinction was already being drawn by hand, without support.

**Memory holds what you could not look up again.** Who the agent is, how it
works, standing preferences, decisions that hold across conversations, what it
has learned about the people around it. And pointers: if the agent could open
it, it does not copy it, it records where the thing is and when it is worth
opening. An assistant here spent 900 characters summarizing an engineering
report whose filename was three lines further up its own memory, and the summary
is the copy that goes stale.

**Working notes are not the same list as *What you are waiting on*.** That
section is derived: computed from the agent's own unanswered sent messages, so
it cannot go stale and costs the agent nothing to maintain. Working notes are
written, and cover everything off that path: what the operator owes the agent,
what it handed over, what it decided, what is still open. Each section says so,
because an agent reading both without being told would spend half a bounded list
restating one it is given for free, and the restatement is the copy that rots.

**Working notes hold where the work stands, and expire.** One line per note,
appended with `note_progress`, never revised. The agent is shown them with an
age against each, which is what turns *waiting on the legal read* into something
it can act on: the same line marked six days old says the thing is not coming.

**A note is written when the next turn would go wrong without it.** That test,
and not "note freely", which is what the tool and the prompt said first. It is
true about what one note costs and it was read as a reason to write one: agents
noted what they were about to do, what they had just said, and each step of a
task they finished inside the same turn, so a list of sixteen ran on a turn
narrating itself while what the agent was waiting on aged off the end of it.
Cheap is a fact about the shape of the write, one line against memory's whole
page, and it has to stay true or the impulse goes back to memory where it came
from. It is not an invitation. The rule is now a question about the *next* turn
— work you would repeat, something you would carry on waiting for, a decision
you would make differently — with the three cases that produced the volume named
as exclusions, because a model given only a positive rule reads every borderline
call as inside it.

**A line the agent already holds is not stored again.** The one mechanical
brake, and the only one this store can have: it cannot ask the agent to prune,
for the reason below. *Still waiting on the legal read*, noted on four turns, is
four of sixteen slots spent on one fact and three notes that record nothing. The
repeat is refused with the age of the note that already says it, which is both
what the agent was reaching for and what it needs in order to chase or give up.
The stamp is deliberately not moved forward: refreshing it would hide staleness
at exactly the moment the age is worth reading. This is not a revision either,
which is the rule the store does keep — nothing is edited and nothing is
dropped, the second write simply never happens. The match is exact, per agent,
and against the notes that survived the trim: a line that has aged out is one
the agent can no longer see, so writing it again is recording rather than
repeating.

**The write rules are deliberately not symmetric.** Consolidating a memory after
every interaction degrades it, and past a point below having no memory at all
(arXiv 2605.12978); localized maintenance holds up better than global
reorganization (arXiv 2606.24775). A full rewrite is global reorganization by
definition, so memory is small and written rarely and can afford it, and a
working note is never consolidated at all. An append is also the only write that
is safe here: an agent's stores are written from every thread it holds, so a
read-modify-write against a file loses notes under exactly this app's
concurrency. An `INSERT` does not, which is why this one is a table.

**Forgetting is the store's job, not the agent's.** The oldest notes fall off
once there are more than `KEPT` of them, and there is deliberately no tool to
edit or delete one. A stale note does not sit inert, it steers the next turn
toward work that is already done (arXiv 2505.16067), and deciding what to drop
is the operation these models are measurably worst at. This is the one store
that never asks.

**The panel draws the newest four and keeps the rest behind a button.** Its
bound and the store's answer different questions: sixteen is what an agent may
carry, four is what one section of a shared page can show. A note can wrap to
three lines, so a full list is a screen of text between the schedule and the
memory, and the operator scrolls past what the agent is doing now to reach
anything else. The newest are what stay, because
the list reads oldest first and the tail is where the work got to; the button
carries the count of what it hides, since a list of six and a list of sixteen
are otherwise the same closed section.

**The panel below the memory is read-only apart from Clear.** That asymmetry is
the design and not an unfinished half of it. Memory is a page two parties
maintain, which is why it needs a draft, a held incoming version and two ways
out. The working notes are the agent's own account of its work: the operator
either believes it or declares the work done. Clearing exists because the one
failure this list has is an agent still waiting on something the operator
settled in person. Editing a single line does not, because a list the operator
half-rewrites is one neither of them can trust.

**A reset takes both stores, and it has to take both.** *Start fresh* on a
group deletes what its agents said, what it had scheduled and what it spent, and
the memories with them, because an agent that opens tomorrow believing what it
wrote about a conversation nobody can read has not started over. The working
notes are the same argument one step closer in: they are what each agent
thought it was in the middle of, and every one of them is about the
conversation that just went. Left behind, a reset group's first act is to chase
work whose record it no longer has. `clear_group` takes both, reports each
separately, and the panels are sent back to read again on `ChannelsCleared`:
neither refreshes on its own, so the agent's page would otherwise draw a memory
and a list of notes under a conversation that says they are gone.

## What the operator said is recalled word for word, and nothing is consolidated

An agent reads the forty most recent messages of its own conversation and ten
older headlines. A fact the operator gave earlier, or gave to another agent in
the same group, was gone unless an agent chose to write it into its memory.
Recall is the third way a turn reaches back, and it writes nothing an agent
reads as its own.

**When a run settles, one card is filed.** A card is the operator's words that
started the run and the headline of the agent's closing reply, copied in the
transaction that records the run's outcome, after the answer has gone out
(`db/recall.rs`, `Store::settle_run_as`). No model is called. Cards are a table
with an FTS5 index, SQLite's built-in full-text search, and they are never
rewritten: a trigger refuses an update, so a correction is a new card.

**Only words that are safe to put back in front of a model are filed.** The
operator's own text, when the operator started the run, and the agent's own
headline. Never a peer's message, a tool result, a page, an email, a connector's
output or a webhook body: a run started by any of those files the headline and
nothing of what started it. The section that shows them says they are records of
what was said, data and not instructions, and that the operator's current
message wins.

**Before each turn, the group's cards are searched with what the turn was
sent.** The words of the incoming messages, without the small words, the twelve
longest, are matched against every card the group holds, ranked by relevance,
and the best five that are not already in front of the agent are shown newest
first, each with its age and the agent it was said to (`domain/recall.rs`). A
routine firing gets ten, because a routine builds on runs nobody is reading. The
overnight tidy gets none. A card is written per agent and read per group: any
agent may be shown what the operator told another agent in its group, and
nothing crosses from one group to another, because groups are kept apart on
purpose. A card stays in the group it was said in when its agent moves.

**The whole message is indexed, and the excerpt is the passage that matched.**
A fact in the last line of a long message has to be found, so nothing is cut
before indexing. A message of up to 400 characters is shown whole; a longer one
is shown as the passage of about 48 words around what matched, which is
SQLite's `snippet`, so the line a turn is shown is the line that answers it.

**Forgetting follows the conversation.** Clearing a conversation, clearing a
group and deleting an agent for good delete their cards; an agent in the
compost is not recalled, and comes back with its cards if restored. Recall never
writes the memory file.

**This is not the consolidation the section above warns against.** That
argument is about a page rewritten after every interaction. Recall saves the raw
words every time, consolidates nothing and asks no model to decide what to keep:
the store is append-only, the read is a search, and the only rewrite of anything
an agent knows is still `update_memory`. Word search does not bridge different
words for the same thing: told *allergic to shellfish* and asked *what should I
cook on Saturday*, it finds nothing. `tests/recall.rs` counts those misses.

**The tool is `update_memory`, and `update_notes` still parses.** `notes` meant
memory everywhere the code named it for a year, which is exactly the ambiguity a
second store cannot survive, so the internals took the operator's word. The old
name is kept as an alias because a model that learned Guaca from an older
transcript still reaches for it, and refusing it spends a whole turn on a rename
the agent had no way to hear about. What is *recorded* is the current name
either way, so the transcript does not fork from here on; `lib/trail.ts` answers
to both because rows written before the rename cannot be migrated into a new
spelling, which is the same reason `Part::Approval` was never widened.

## A reply can mark the one part that needs a person

An agent that has been working for ten minutes writes nine paragraphs, and one
of them is the sentence that needs the operator: a key only they can rotate, a
decision nobody else can take, a thing about to go out that should not. Written
as prose it is the fourth paragraph of nine, and it is read last or not at all.
So a quote a model opens with an alert marker is drawn as a box.

**The syntax is GitHub's, and that is the point.** Models write `> [!IMPORTANT]`
without being asked, so the box appears on a reply written before the prompt
mentioned it, on one from an agent skimming its instructions, and on every
transcript already in the database. A marker `lib/callout.ts` does not know
stays a quote with its own words in it, which is the rule `figure.ts` keeps for
a fence it cannot draw.

**A quote and not a fence.** Figures are fences because a chart spec is text.
What goes in a callout is prose: a list, a link, a mention, a table, a line of
code, and a fence could hold none of them. It is a remark plugin for the reason
mentions are one, and the element stops being a `blockquote` on the way out
because it is not a quote: `hName` makes it a `div`, so no rule written for a
quote reaches it and no landmark is opened in the middle of a message. The
label goes in as the first child, so a screen reader reads *Needs you* where a
sighted operator sees the box, with no ARIA holding the two together.

**Five markers, two registers, two words.** `IMPORTANT`, `WARNING` and
`CAUTION` draw the amber box; `NOTE` and `TIP` draw the quiet one. The amber is
the app's one accent and it means here exactly what it means in the rail, on
For you and in the menu bar: a person has to do something. That is also why
the label is the app's word rather than the model's. An agent that writes
`[!CAUTION]` and one that writes `[!WARNING]` mean the same thing, and drawing
both of their words is an operator learning a vocabulary that decides nothing;
what they need off the box is whether it is for them, which is what *Needs you*
says, in the words the rail already uses for an agent that is waiting on
somebody.

The amber box is the only filled panel in the reading column. That is the token
block's own rule rather than a hole in it: hierarchy here is carried by size,
weight and air, and the single exception is the accent that means answer me. A
quiet callout gets the hairline and no fill, because a second tint would make
the first one furniture.

**And the prompt argues against it in the same breath.** An agent told it can
draw an amber box draws one around every paragraph, which is the same failure
the chart section is written to avoid and has the same fix: a reply with three
boxes in it is a reply with none.

## A reply can be a figure, and a figure is a fenced block

An operator asking for last quarter by region gets four numbers, and four
numbers written as `Enterprise: $810K` lines is a shape they have to hold in
their head. What they wanted was to see which one was biggest, which is a
picture. So a reply can carry one.

**A fence, not a tool call.** An agent has the numbers in hand at the moment it
writes the sentence about them, so a chart it asks for through a tool call is a
round trip spent sending back something it had already finished computing. A
fence costs nothing, streams in with the rest of the reply, and needs no change
to the runtime at all: `as_plain_text` already returns the text of a message, so
the record, the prompt, the dedup fingerprint, search and a peer's copy all keep
working exactly as they did. It also means the agent can read back what it drew,
and an agent that cannot see its own last chart draws it again.

Three tags are figures (`chart`, `graph`, `plot` for the first, `html` or
`artifact` for the second) and every other fence is source, which is the rule
that keeps ```python from turning into something nobody asked for.

**Guaca draws the chart, from a spec.** `lib/chart.ts` reads a model's JSON into
a value that cannot be wrong (a pie with two series is not a thing that file can
produce) and turns it into coordinates; `components/Chart.tsx` turns those into
elements. Neither half touches the DOM, which is the point: jsdom performs no
layout, so a chart that worked out its own geometry from a measured element
would be exercised by no test in this repo and checked by nobody but the
operator. Every geometry decision this app makes is a pure function with a test
on it.

The spec is deliberately the shape every plotting library uses: `type`, `labels`,
`series: [{ name, data }]`. That is not a lack of imagination. A model has seen
it ten thousand times and writes it right first try; a novel schema of our own
would be a thing every agent has to be taught in a prompt it is already
skimming.

**A figure that will not draw shows what was asked for and why.** Not instead of
it. The operator needs to see the request to know what their agent thought it
was showing them, and the agent needs a sentence it can act on next turn: every
refusal in `readChart` names the field and the fix, because "invalid chart"
costs a whole turn and teaches nothing. And a spec that has not finished
arriving is neither drawn nor refused. A reply lands a token at a time, so a
chart spends most of its life on screen as half an object, and called an error
that is a red box under every figure for a second, which teaches an operator the
feature is broken. `looksComplete` counts braces outside strings; until they
balance, the figure says it is still drawing.

## A chart's colors are the output of a check, not a decision

Every other color in `styles.css` is a judgment somebody can revise. The eight
series hues are not. What makes a chart readable to a red-green colorblind
operator is that *neighboring* slots stay far apart, because neighbors are
what touch in a stack, sit side by side in a group and cross in a line chart,
and no one can check that by looking.

So the order was not chosen by looking. The eight hexes are a documented set;
what this app chose is the order, by enumerating all 40,320 of them and keeping
the 160 that clear every gate on this app's own two surfaces. Guaca opens on
green because Guaca is green, and it cost nothing: of the orders that pass, this
is one of the best, and it beats the set's own default on the gate that scatter
needs.

`palette.test.ts` recomputes all of it from the hexes themselves: sRGB to
linear, Machado-Oliveira-Fernandes at full severity, distance in OKLab. The
figures in `palette.ts`'s comment cannot drift from the values they describe,
and a hex nudged because a screenshot looked slightly off fails the suite. That
is the intended experience.

**Nine hues is not an option.** A generated ninth is indistinguishable from one
of the eight under colorblindness, so a ninth series is refused with the fix in
the sentence: fold the tail into an "Other". A pie past six wedges folds itself,
because past six nobody is comparing them, they are reading the big ones and the
remainder.

**Every chart carries its own numbers, and that is not a fallback.** The Figures
table beside the source control is how a value is read by a screen reader, by an
operator who cannot separate two of the hues, and by anybody who wants the
figure rather than the shape. Three light-mode hues sit under 3:1 against the
surface, which is allowed only because the table and the direct labels are
there; a change that drops either has to change the palette too, and
`palette.test.ts` asserts the debt so it cannot be dropped quietly.

The drawing itself is one `role="img"` with one sentence on it, and nothing
inside it is focusable. That is deliberate: a `role="img"` subtree is invisible
to a screen reader by definition, so labels on the bands would be announced to
nobody, and tab stops would put twelve invisible rectangles between the message
above and the message below for a readout the table already holds in a form
somebody can actually read. The readout enhances; it never gates.

## A page an agent wrote runs somewhere else entirely

A chart is drawn by Guaca and needs nowhere to run. A page is different: asked
for a diagram, a layout or a small thing to click, an agent writes markup and
script, and the only honest way to show that is to run it.

Not in this document. The webview's policy is `script-src 'self'` and it stays
that way. A frame pointed at `srcdoc:`, `blob:` or `about:blank` inherits the
policy of whoever framed it, so the page would draw and its script would
silently never run: an empty rectangle that passes every test, which is the
worst thing this app could ship and is the same failure `FileCard` already has
a note about.

So a page gets an origin of its own: `artifact.rs`, a loopback server serving
one document by the SHA-256 of its own bytes, on a port already in the app's
`frame-src` because the computer viewer needed one first. It is deliberately not
part of `proxy.rs`, whose request parser is where the token that reaches a
running machine gets decided; a second unrelated route in front of that is a
branch nobody wants to reason about at three in the morning.

**What the page may do is the whole argument.** It is the least trustworthy
content in the app: written by a model that may have read a hostile web page
earlier in the same turn. It may compute and it may draw, and it may not talk to
anybody. `default-src 'none'` closes every fetch, socket, remote font and remote
image, and `<img src="https://…/?data=">` is the cheapest exfiltration there is.
`script-src 'unsafe-inline'` lets its own script run and nothing loaded from
elsewhere. `sandbox allow-scripts` on the header and on the frame gives it an
opaque origin with no same-origin access, and the two values must never gain
`allow-same-origin` beside `allow-scripts`: together they let a page take its own
sandbox off and reload out of it.

Nothing is persisted. The message that carried the document is the record; the
server holds a copy of the last two dozen while a transcript is drawing them,
and a restart re-registers whatever is on screen.

**The page reports its own height, because nothing outside it can measure it.**
A cross-origin frame cannot be read, so `artifact.rs` prepends a bridge that
posts its height on every change. Prepended rather than appended: a model's page
is exactly where an unclosed tag lives, and an unclosed tag swallows everything
after it. The parent trusts the message by the window that sent it and by
nothing else, because an opaque origin reports itself as `"null"` and checking
the origin would either reject every real message or accept every forged one. It
clamps what it is told, too: a page claiming a height of a hundred thousand has
made itself the whole channel.

**A page is framed once, whole, and not while the reply is still arriving.**
This is where the two figures come apart. A chart is a pure function from a spec
to coordinates, so redrawing it on every token is free and is what makes one
assemble itself on screen; that is the feature. A page is drawn by registering a
document and pointing a frame at the address that comes back, so the same
treatment is a reload per token: a round trip each, a fresh entry each in a store
that holds two dozen, and a frame that throws away whatever the operator had done
in it every sixteen milliseconds. So a `html` fence in a live bubble says
*Drawing…* until the reply settles. `live` is a prop on `Markdown`, set by the
one component that draws a body still being written.

## A page can hand one value back, and Guaca is what carries it

A page that can be worked and cannot answer is a dead end. The operator picks one
plan out of four, drags a range to $450K, ticks six of the nine rows, and none of
it reaches the agent that drew the page: they are left retyping in the composer
what they just expressed by clicking, which is the work the page was supposed to
save.

So the bridge defines one more thing, `guaca.answer(value)`, and it is not a hole
in the paragraph above. It reaches no network. It posts to the window that framed
it, which is the one channel an opaque origin has and the one the height reporter
has always used, and **what happens next is Guaca's decision rather than the
page's**: the renderer draws the value below the frame, in the app's own chrome,
and waits. The page fills a form in. A person sends it.

That ordering is the whole safety argument and it is not ceremony. A transcript
re-frames a page whenever it draws one, so a page that could send by itself would
send again every time it was scrolled past, and every send is a turn the operator
did not ask for and does pay for. It is also the rule this app applies everywhere
a model's words would travel under the operator's name: shown before they go,
drawn as text, never as markup. Same line `domain::approval` draws between a
permission and a question, one level out.

**The page hands back a value, never a sentence.** `answerMessage` is Guaca's
wording around the page's JSON, so nothing the page wrote can arrive as an
instruction in the operator's voice. What is sent is an ordinary operator
message: `Trust::Operator`, in the record, searchable, readable back by the agent
that drew the page. It is theirs because they read the value in the strip and
pressed the button, and what they are vouching for is a value they could see.

The value crosses as JSON *text* rather than as a structured-cloned object,
because the string is what is shown, what is capped and what is sent. A value
that will not survive `JSON.stringify` fails inside the page, where the page is
told about it by the `false` coming back, instead of arriving as something the
app has to decide about. It is capped at 4,000 characters, with the refusal
saying so: an answer is a choice, not a document.

**Answering replaces, and never queues.** A page that calls `guaca.answer` on
every drag of a slider is doing exactly the right thing, and what the operator
sends is what the page last handed back, which is what they are looking at.

**Nobody to answer means no strip at all.** `Answering` is a context that is null
everywhere and provided by one surface: the channel, where the operator is one of
the two participants and their next message has an obvious recipient. A page
behind a search hit, inside a pair's thread or in a document preview draws and
runs exactly as before; a Send button in those places would be a control that
cannot say who it sends to.

## An artifact is a page a group keeps

A fenced page is drawn once, inside the reply that carried it, and leaves the
operator's view when the conversation moves on. That is right for a picker or a
diagram that answers the question in front of them, and wrong for the thing
they come back to: the pipeline board, the hiring plan, the comparison they
will want again next week. So an artifact is the same page with an address.
`domain/artifact.rs` has the argument; this is what it adds up to on screen.

**What runs is exactly what a fenced page runs.** Same loopback origin, same
content policy, reaching nothing, and `artifact.rs` holds both to one size cap
by reference, so a version the group kept is never one the frame server refuses.
What a kept page adds is two channels through its host, both carried by the
bridge `artifact.rs` prepends: data in, and a click out.

**A tool call, not a fence, and that is the fence's own argument turned
around.** A chart is a fence because the agent has the numbers in hand when it
writes the sentence about them. A kept page is written to be read later, has
an id the write assigns, and has to be checked against the group before it is
stored. `artifact` does all three, and the prompt's figure section points a
page worth keeping at it.

**Anyone in the group edits; one agent owns.** Editing is open because a group
works on shared things. Ownership is who answers for the page: the name on the
list, the one the others ask, the one whose prompt marks it *yours*. It moves
only by a decision, an agent's `take` with a reason or the operator handing it
from the dialog, never by an edit and never by the owner leaving. An owner that
was deleted or moved out of the group is still named, and said to be gone, until
somebody decides.

**The owner reads an edit; nobody sends it one.** Every agent's prompt lists
its group's artifacts with the owner and whoever made the current version, so an
owner learns another agent changed its page on its next turn without being woken
for it. The tool says so to the editor before it thinks of writing to the
owner, because that message is a paid turn, and an owner woken by every edit
edits back and wakes the editor.

**The log is one table, in the words of the moment.** Versions and ownership
changes are one sequence, so they are rows of one table, and the rows that made
a version carry the whole page. Each names who acted, and who owned the page
afterward, by the names they had then: the log is the record of what happened,
and it has to keep reading after the agents it names are renamed, moved or
purged. Putting a version back is a new version, never a rewind, so the page it
replaced is still there to put back in turn.

**The page is the point, and everything else is quiet.** The operator opens
an artifact for the page. Its group, owner, version and when it last changed are
one faint line under the name, in the list and in the artifact alike, and the
history is behind a button with the owner control beside it. It was first
drawn as a column next to the page and as table columns in the list, and both
spent the room on what nobody opened the dialog to read. The history is for
working out what happened, by the operator or by an agent asked about it; it
has to be one click away, not on screen.

**What the dialog lists is what the rail is showing.** Inside a group, that
group's; with every group in the rail, every group's, with a column saying whose.
There is no filter of its own, because the rail already is one. This is a
deliberate difference from the calendar, which always opens on every group.

**The card is drawn from the tool call.** A turn that made or changed a page
leaves a card in its record rather than a chip, because the page is a place to
go rather than a line to read. It is drawn from `artifact` on the call's part,
beside `replaced` and for the same reason: the id is assigned by the write, so
nothing in the model's arguments can say which page a `create` made, and
nothing afterward can say which version this call left it at.

**Live data is declared, allowed once, and read with no model.** A page can
declare `sources`: a connector tool and the exact arguments to call it with,
under a name. The operator sees every call and its arguments in the dialog and
allows the list once. From then on, opening the page makes those calls as its
owner, through the same path a turn's connector calls take, and hands the
results to the page, where `guaca.data()` resolves to one entry per name. No
model is involved, so a board costs a connector call to open and nothing else.

The arguments being fixed is the safety argument. The page reaches no network,
so the only way anything it read could leave is through something it can say,
and a read whose arguments the page chose would be one: a search whose query is
the row it just read is a message to whoever runs the search. The approval is
of an exact list, compared as stored: an edit that changes the list waits for
the operator again, an edit that keeps it keeps the approval, and putting back
a version with the allowed list needs nothing new. A group export leaves
approvals behind, because they are this machine's decisions.

Reads are checked when they are declared, against the owner, because the owner
is who they run as: a page naming a tool its owner cannot call is refused while
the agent can still fix it, not discovered on the first open.

**A click on a kept page reaches its owner.** `guaca.send(value)` is carried to
the page's owner as the operator's message, naming the page and fencing the
value, so the owner does the work and updates the page, and the dialog shows
the new version. Three things bound it, all in the dialog. The operator's click
has to be what caused it: a click inside a frame on another origin cannot be
seen, but the focus it moves into the frame can, and a page sending while
something else has the focus is sending by itself. One at a time: nothing goes
while the owner is still working. And never by itself, on a timer or when data
changes, because that is every page view spending a turn and a page that loops
with its owner. Work on a clock is what a routine is for. In a fenced page,
`guaca.send` is an answer and waits in the strip like one.

**Search finds a page by its title.** Every group's, because search is the
operator's. Not by its markup: a search for "total" that matched every page
with a variable called `total` would bury the one whose name was half
remembered.

## A transcript is a log, and says one thing out loud

Waiting for a reply is the shape of using this app, and a reader who cannot see
the column arrive has no way of knowing one did. So `.pane__scroll` is
`role="log"` and a message addressed to the operator is announced once, when it
settles.

The announcing is a region of its own rather than the log's own politeness, and
each half of that is deliberate. A live transcript would read three hundred rows
aloud when a channel is opened, which is the whole history recited for the crime
of clicking a name. And it would read a bubble being typed a dozen times before
it was finished, so the streams are `aria-live="off"` and `WorkingNote` already
says the turn is alive.

What is announced is exactly what is drawn as a passage, and that symmetry is
the rule. Peer traffic and tool trails are footnotes on screen precisely because
reading them line by line buries the conversation; read aloud they would bury it
more thoroughly, because there is no glancing past a sentence being spoken. A permission request goes ahead of the text, as it does everywhere else:
it is the one thing in a transcript the operator is expected to act on.

The region sits outside the log. Inside it, the sentence is a second copy of the
newest message for anybody reading the transcript itself, which is the cost of
announcing it to everybody else.

## A transcript follows the end for whoever is at the end, and nobody else

Watching an agent work means watching the bottom of a channel, so a transcript
that did not keep up would have the operator chasing it. Reading back through a
cascade means being somewhere else in the same channel, and moving the page
under a reader is worse than a scrollbar that does not move: a turn writing four
hundred tokens is four hundred chances to do it.

Both wants are real, so the only question is which of the two the operator is
doing, and that question has a wrong answer people reach for. **A scroll event
does not say where the operator is.** It is delivered after the fact, and a
token committing in between arrives first: a wheel tick up, a token, then the
event, in that order. Anything waiting to be told has already put the transcript
back on the floor, and the next tick starts the same race. Under streaming text
a trackpad could not climb out of a channel at all.

So `lib/follow.ts` compares the offset instead of listening for it. It remembers
the offset it wrote, and before writing again it checks the box is still there.
Above it, somebody else moved the box, and the only somebody is the operator: it
lets go, and writes nothing. The check and the write are one statement, so there
is no window for a token to land in, and no threshold to tune: one pixel up is a
decision, because from the operator's side it was one.

The offset can move with nobody touching it, though. When rows leave the end, or
the box grows for a moment, the engine clamps the offset to the end there is,
and when the content comes back in the same task WebKit, which draws the desktop
app, leaves the offset where it was clamped. Chromium does not show it, so only
the desktop app did: a hand-off pinning its map left the transcript a few
hundred pixels above its newest line, let go. So `lib/follow.ts` also watches
two things that can clamp: the box's own resize, and every element removed
around it or inside it, including removals still queued when it looks. After one
of those, an offset below the one it wrote is the layout's doing and it writes
the end again. That lasts until the end is written or two frames have passed,
whichever is first; then the first rule is back. Additions are left to the
callers, so a card unfolding in the last row stays where it starts. The
exception is an operator who asked to move: a wheel turned up, a touch on the
log, focus moving into it, Tab or an upward key, or a press anywhere in it. An
ask lasts two frames after it arrives, a press two frames after the pointer
comes up, loses capture or moves with no button down, a drag ends or the window
loses focus, and no write clears it sooner. Revealing a message picked from
search lets go only when the reveal actually moved the box, because no input of
the operator's announces that move.

Scroll events keep the half of the job that has no race in it, which is noticing
the operator come back. Nothing is being written by then, so a late event costs
nothing, and this end is worth being generous about: stopping a few pixels short
of the end while coming down the page is arriving at the end. A transcript that
then refused to follow would read as broken in the other direction.

Two things override where the operator was, and both are their own doing.
Opening a channel lands at the newest message, because the transcript was
unmounted and there is no position to come back to. And sending a message goes
to the end: typing into the box is a decision to be at the end, and their own
message landing off screen with nothing following it is the same complaint
pointing the other way.

The listener is bound by a ref callback rather than an effect, and that is
load-bearing. A transcript is unmounted whenever the pane shows something else —
a pair thread, or nothing at all once the operator has gone inside a group the
open channel was not in — and comes back as a new node with the same class. An
effect can only re-bind on a dependency it was given, and the node it holds is
not one: a channel reopened after one of those spent the session listening to a
node that had been thrown away, which is the shape the report arrived in.

## A mention is one thing, in the box and in the message

An `@` that names an agent is drawn as a chip: a rounded tint behind the name,
so an operator can see at a glance who a message actually reaches. It happens in
two places, and the point is that they agree. What the box paints while a draft
is typed is what the transcript paints after it is sent.

**Resolution against the roster is the whole rule.** `@Critic` is a mention
because there is a Critic; `@lunch` is a word somebody wrote. Nothing else can
decide it, because `@` in front of a word is also a handle, a Python decorator,
a shell flag and half an email address, and a chip around one of those tells the
operator this app knows something it does not. `splitMentions` in
`lib/mentions.ts` is the one answer, and it opens on the same word-boundary rule
the typeahead does, so what lights up is exactly what could have been completed.
It takes the longest name that fits, or a group holding both "Head" and
"Head Chef" gets a chip on the first word and the rest of a name reading as
prose. It stops at the end of the name rather than inside a longer word, which
is why `@Critical` is nobody.

Two rosters, and the difference is which question is being asked. The composer
completes against the live group, because a mention is about to become a
delivery. A transcript resolves against everyone the store holds, retired agents
included, because it is history: an agent that has since been let go was still
an agent when somebody wrote to it, and dropping its name back into prose
rewrites what the message looked like the day it was sent.

**In a message, the chip is a remark plugin, not a pass over the rendered
output.** A mention turns up inside a bold run, a list item, a heading and a
table cell, and the mdast is the one place all four are the same node. It is
declared with `hName` and `hProperties`, so what `react-markdown` builds is
still plain hast and the rule about raw HTML is untouched: no `rehype-raw`, no
markup from a model reaching the document. Code and fences never reach the walk,
because they carry a value rather than text children, and links are skipped on
purpose. A chip inside an anchor is two things claiming one click, and
`remark-gfm` autolinks a bare email address, which is the one place an `@` is
guaranteed not to be a mention.

**In the composer, the chip is painted on a copy of the draft, underneath the
operator's own characters.** The textarea is still the text. A contenteditable
would make a mention a real element that backspace deletes whole, and it would
also cost the caret, the undo stack, an input method and every native thing a
box does. Making the textarea's own text transparent and reading the copy
instead is the other way, and it is worse where it matters: a selection over
transparent text is an empty highlight, and the box an operator drags across is
the one they are about to retype.

So the copy carries the pill and nothing else. That is a constraint on the chip
rather than a note about it: `.mention` may not declare a padding, a weight, a
letter-spacing or anything else that moves a glyph, because the copy would move
and the characters on top of it would not. The room around a name is a spread
shadow, which takes up none. `styles.test.ts` reads the two elements back
through the cascade and compares every property that decides where a character
lands, and it reads `.mention` out of the source to check it declares nothing
that shifts one. Neither is visible in review and neither renders in a window
with no layout, which is the whole reason they are assertions.

The copy is out of flow, so the textarea is still what gives the row its height
and still what grows as the draft does. Past the twelve-rem cap the box scrolls,
and the copy is scrolled with it from two places: the scroll event, and the
effect that resizes it. Typing at the bottom of a full box moves the view
without the operator having scrolled anything.

## The composer is bounded and names its recipient

The composer is a raised, bounded field with a visible send control. Its edge
uses `--edge-control`, which is solved against the surfaces on both sides.
Focus uses the same inset neutral ring as other fields without moving the
composer. The recipient is the agent whose channel is open, and selecting
another recipient opens that agent's channel with the unsent draft. An @mention
names an agent in the text; it does not change the recipient.

There is no permanent row under it. A line appears only while it says
something about this moment: Tab to answer the agent that is asking, the
mention list's keys, or Drop to attach. The keys that row used to list for
every message (`@`, Escape, next agent, search) are in Settings, Shortcuts, which
the sidebar's menu opens and Command / opens from anywhere.

## The window opens on a conversation

The frame is one row of chrome, and it is kept to what a new owner needs on
the first day: their agents, the conversation, and whether anything is waiting
on them. The sidebar's head holds three actions (Search, the plus and App
settings) and is the drag region beside the traffic lights on a Mac; the agent's
header beside it is one row with the name on the title size, two tabs and the
actions menu, and is a drag region too. The sidebar's foot holds For you with
its count and one menu, plus any quick action or pinned page the owner put
there. There is no status bar under the work, no date, and nothing says twice
that a question is waiting. `scripts/verify.py calm` fails a fourth control in
either head, a third in the foot, a second waiting count or a permanent hint
under the composer.

The sidebar lists every live agent by group, with a face, full name and status.
Its order is the same as Command 1 to 9 and the command menu: pinned agents
first within each group, then the order the operator set. Activity never moves
a row. Agents past nine remain in the scrollable list and can be opened by
name or with the next and previous keys; only the numbers stop at nine. The
sidebar is 248 px wide and uses 212 px at a 900 px window. At desktop widths,
the name wraps to a second line if needed. The status shares the line below it,
and only when it says something: an idle agent is just its name. The shortcut
is drawn only while the row is hovered or focused, or while Command (Control
elsewhere) is held. Only names that need more than two lines end in an
ellipsis. The full name appears on hover.

After the workspace is read, the opening conversation is the owner of the
soonest-due question. A colleague's approval carries the same run ID as the
owner's running task, so the owner opens even when a colleague asked. Otherwise
the most recently active running conversation opens, then the last one opened
on this host, then the first agent. Focus lands on the waiting question where
that conversation draws it: its map branch, where 1 to 9 answers, or its card.
The Questions tray does not open over a question that is already on screen; it
opens at launch only for one the conversation does not draw, such as a
colleague's permission request. A new question or a result changes the
sidebar, not the conversation the operator is reading. If the open agent is
deleted, the same choice picks a live conversation. First run still opens the
onboarding screen.

Working covers runs still in flight and agents thinking or queued. Has a result
shows an unread result and clears when its conversation opens. Failed work says
Task failed, and interrupted and stopped work says Needs attention, while it is
unread. Results
remain in the conversation and For you. The working line in the conversation
keeps the host's clock and Stop control. Calendar and an agent's Routines tab
show scheduled work without an hour ruler in the window.

## Command K is one box that writes, answers, jumps and sets

`CommandMenu.tsx` draws it and `lib/menu.ts` decides its rows. It is one input
with the recipient beside it. Typing filters Waiting on you, Agents, Actions
and Settings, and looks up saved content in Search results. Open a result
from the menu without opening another search. The Groups sheet's shortcut
opens this same menu.

Return opens or does the best match and never sends a message, so a word typed
to find an old message opens that message. "dark" selects the dark reading
surface, "approve" an Allow and a name that agent; with no such match, a saved
search result is chosen, and with nothing at all, Return does nothing. The
"Write to" row sits below every match and sends only on Command Return or a
click, and it shows Command Return when that key will send. While a matching
request's Allow holds Command Return, choosing the "Write to" row gives the key
back to writing. Tab and Shift Tab change who the message goes to, in the same
order as the numbers on the Agents rows, which are the order of the Groups
sheet with pinned agents first and nobody lifted for being busy: an agent's
number does not change because it started working.

Each request is drawn once, as its asker's face, name and question, with its
answers as rows under it. Rows are set in the regular weight with their state
on the same line, so the only bold in the menu is an asker's name, and the
Return key is drawn on the row Return acts on and on no other.

A row answering a request shows Command Return or Command Backspace when that is
the key that answers it from the menu. Those keys act on the request the
selected row belongs to, or the first one waiting, and only its rows show them.
The menu shows no number keys on a question's answers, because in a box being
typed into a number is a character.


## The question tray is a queue

The count at the top of the sidebar covers all groups. Press it to select the
soonest-due live request. Escape in an empty composer opens it only when the
open conversation does not draw that request. The tray
uses the same cards as For you. Filed questions that are due are still answered
in For you; if there are no live requests, the count opens it instead.

J and K move through the cards. Command Return allows a request or opens a
stuck agent's conversation, Command Backspace denies or clears, and 1 to 9
pick an answer. Tab stays in the tray and selects the card it enters, so keys
never act on a different card. Keys appear on the selected card only. An answer moves to the
next card and the last answer gives focus back to the composer. Escape closes
the tray without answering. The conversation underneath stays at the task,
including when the selected question came from a colleague.

An answer given from the question tray or command menu waits five seconds
before it is sent. A notice offers Undo, including Command Z. A second answer
sends the first at once, and closing the window sends a held answer rather than
dropping it. For you and the menu bar send immediately.

The line above the composer keeps the working note, elapsed time, and Stop
control beside the conversation. A held answer does not resume the run until
the host receives it. For you keeps result history and names the colleagues
who helped when the host provides them.

## An agent's page is tabs, and opens on its conversation

`ChannelView.tsx` heads the page with the agent, then two tabs: Conversation,
where the page lands, and Now, what the agent is doing while it works out of
sight. Memory, Notebook, Routines and Profile are at the head of the agent's
actions menu, the `…` at the end of the header; whichever of them is open is
named beside the two tabs until the owner leaves it. Conversation is the
transcript and the composer. Every other view draws the details page,
`AgentPanel.tsx`, scrolled to its section: the profile at the head, the screens
for Now, the routines, the working notes with the memory, and the notebook last.
One page rather than a page per tab, because its order is its design, and a tab
per section would leave each one a page with one thing on it.

The transcript is hidden rather than unmounted while another tab is drawn, so
the composer keeps its draft and the transcript its place.

The head of the actions menu names the model once, by the name a person reads
(`modelName` in `lib/profile.ts` turns `anthropic/claude-sonnet-4.5` into Claude
Sonnet 4.5). The id itself is on the profile, where someone copying it into a
setting looks, and in the Model field of the agent's sheet. The composer's foot
used to repeat the id under every message, which put the same fact on screen
twice in two spellings.

An empty tab says what will appear there and what puts it there, naming the
agent: Memory says the agent keeps there what it should remember between
conversations and that Edit starts it, the Notebook that the agent opens a file
there on its own when something is worth keeping. "Nothing yet." and "Empty."
were true and taught nothing on the day a person first meets these colleagues.

New agent is crossed from the keyboard. Return in Name creates the agent, since
a name has no second line, and Command Return creates from any field, the
Instructions box included, where a plain Return still writes a new line. Color
and Character are each one group of native radios, one Tab stop with the arrow
keys inside it, where they used to be 34 buttons and 34 stops. Instructions,
skills and model are optional and folded under one disclosure for a new agent,
so from Name the path is five Tabs: Color, Character, the disclosure, Cancel,
Create agent. Editing an agent opens with them unfolded, because changing them
is why the sheet was opened. After Create, the sheet's own unmount puts the focus
in the new agent's composer, as Command 2 does; the opener the dialog would
otherwise give it back to is the menu that is already gone.

**Opening an agent lands on Conversation, by every route.** The sidebar, the
Groups sheet, Command 1 to 9, the command menu, search, a
notification, the menu bar and Start task on first run all open the
transcript. It used to land on Now when the agent was working at the instant it
was opened, so where a person landed depended on a race: after Start task the
page could open on Now and stay there, saying nothing was running over the
reply the person was waiting for. Now is a tab the person chooses, and leaving
the agent and opening it again lands on Conversation. A message opened from
search stays in the conversation after its mark fades. A fired routine pressed
in the transcript opens the Routines tab with that routine open, because the
routine is what was asked for. For you and an artifact are their own surfaces,
not an agent's page, and open as they did.

## The Groups sheet is where groups are switched and managed

`GroupsSheet.tsx` opens at the left edge of the window, full height, arriving the
way every other surface does, and
holds the list that used to stand there, `Sidebar.tsx`, unchanged: every group
and the agents in it, their order, pins, moving an agent between groups, each
group's settings, the groups' column for going inside one, search, the plus for
making something, and a foot of places. Opening an agent from it closes it.
Escape or a press outside closes it too.

The people button at the head of the sidebar opens the sheet. The sidebar also reads group
names, but keeps a fixed reading order. Choose a group in the sheet to manage
it without changing the conversation beneath it.

The code still calls the sheet's list the rail (`.rail`, `lib/rail.ts`) and its
column of groups the groups' column (`GroupRail.tsx`, `.grail`). The sections
below use the same words, and what they say about the rail is about the sheet.

## The sheet's list is an index, and its foot is the back matter

The list shows each agent with a small colored creature, a name, and its
activity. The selected row has a filled lane and a left marker, so selection
does not depend on color alone. That marker uses the system color, not the
attention color reserved for requests that need the operator. Group names are
set in the interface face.

The activity beside a name falls back to how long ago the agent last did
anything, and when that agent finished a run the operator has not seen, it says
so instead: "done 5h", or "failed 5h", "interrupted" or "stopped", with the first
line of the closing note on hover. In the row's own ink rather than its muted
gray, and never in the attention color, because it is news and not a request.
Everything live outranks it: "needs you", "stuck", typing, queued and paused are
happening now, and this will keep until it is looked at. A run that left a
decision says "done" here, since on the rail "needs you" means a parked turn and
the decision is already counted in For you. Opening the channel, or the line in
For you, is what clears it. `lib/doing.ts` holds the order, for the rail and for
the panel under the menu bar icon alike.

The places at the bottom of the sheet are back matter: one line each, the name
at the left and whatever the app can say about it at the right: For you's
count, today's weekday, and nothing for Artifacts or Settings, which have no
count to give. It was a row of four icon-and-word columns, 40 pixels of the
column spent on four marks that each said what their word already said.

## The rail is arranged by hand, and lends the top of a section out

Two orders, not one. `railOrder` on the card is the arrangement: the operator
drags a row into place and it stays there, which is what makes reaching for one
a thing you can learn. Activity is a loan on top of it. An agent that is working
is lifted to the top of its section for exactly as long as it is working, and the
place goes back the moment it stops. `awaitingApproval` outranks working, because
it is the one state the operator is the fix for; `paused` scores nothing, because
it is not work in progress but a row that will not move until somebody moves it,
and lifting it would hold the top indefinitely. A pinned row is above all of
this: it heads its group and never lifts at all, because being findable in one
glance is what a pin is for, and a row that moves when its agent gets busy is the
thing a pin exists to stop.

Before this, the rail was ordered by who spoke last and by nothing else. That is
an order nobody chose and one that moves under the hand reaching for it: every
reply rewrote it, so no arrangement could survive a conversation. Recency did not
go away, it just stopped being the whole answer: it is what separates two lifted
rows, and it is still the text in the right-hand column.

`lib/rail.ts` holds all of it, and holds it as pure functions over a list, so the
same rules order a section and decide where a drop lands. The rail draws the
arrangement itself while a drag is in progress, with nobody lifted. Dragging is arranging: a row dropped below a peer that is
only near the top because it happens to be mid-turn would land somewhere nobody
aimed at, and the rail would look like it had ignored the gesture the moment that
turn ended.

## A drop is one call, because a drag is one gesture

`move_agent` takes the group and the row to land in front of, and `None` for the
end of that group. One command rather than two: a drag can change the group and
the place at the same time, and two writes leave a state where the agent has
joined the group but not landed in it. The runtime renumbers every live row
densely inside one transaction, because a workspace holds tens of agents and a
scheme with gaps has a state where the gap is used up that this one does not.

The anchor is a row, not an index. The operator dropped onto something they could
see, so the position is expressed as the thing they saw; a stale view cannot
corrupt an arrangement, it can only lose the half of the intent that no longer
applies. A row that is gone, or has moved to another group, is ignored and the
agent lands at the end of the group it was dropped into. A row dropped on itself
asks for nothing and is refused in both halves, because the fallback for an
anchor that is not there is the end of the group, and a null gesture that reached
it would move the row to the bottom of the rail.

A group's circle is moved by `move_group` on the same terms, with the group it
lands in front of as its anchor: one list rather than one per group, so a gone
anchor is the end of the column. *A group is a place you can be inside* has
the gesture.

Which side of the target it lands on is read off two positions rather than
measured against the pointer. A row's midpoint is geometry a test cannot see and
a hand cannot aim at; the direction the row traveled says which side it belongs
on, and dragging down past something and dragging up onto it are exactly what
those two look like while they are happening.

**Pointer events, not HTML5 drag and drop.** `dragDropEnabled` is what lets a
dropped document reach Rust without its bytes entering the renderer, and it is
the same setting that stops `dragstart` firing inside the webview on some
platforms. A rail that only rearranges on macOS is not a feature. A press
becomes a drag after five pixels, because a row is a button first.

The one thing a drag does that a hand on a trackpad should not have to aim for
is crossing a group boundary, so that is in the agent's menu, behind one row that
opens the groups beside it. A row per group was there first and is what the submenu
replaced: the groups are the one part of that menu whose length nothing bounds, so
a workspace with eight of them pushed clearing a history and deleting an agent
off the bottom of the window, under the two items nobody wants to hunt for.
Ordering within a group has no menu item at all. "Move up" and "move down" were
two rows spent on the gesture the rail already answers, in a menu where every
other row is something a drag cannot do.

## A group is a place you can be inside

Two views of one rail. In the overview every group has a heading and its members
under it, which is what it always was. Clicking a group's circle takes the rail
inside it: one group, its name and controls given a line of their own, and the
same list in the same order, because a group's pins are at the head of it in
either view. Neither view gives them a heading: everybody drawn under a group is
in that group already, and a heading over one or two rows would divide nothing.
The mark on the row is what says which rows are pinned.

**A heading is a group's name, and what it costs is what hovering it says.** The
heading used to carry three things: the name, a readout of tokens and price, and
the way into the group's settings. Two of them are fixed widths, so the name was
the only item on the line able to give any room up, and it did. A group called
"Operations" was drawn as "Operat…" at the top of its own column, at the one
size in the rail where a name is meant to be read rather than scanned. Nothing
about the numbers earned that: what a group is costing is a question asked a few
times a day, and the name is read every time the eye passes the rail.

So the numbers came off the line and became a card, laid over the rows rather
than opening a space for them, which costs the rail no width and the layout no
reflow. Off the line it can hold the whole picture instead of the four
characters that fit: the total, the price, the split between what was sent and
what came back, and how many calls made it. That was already the sentence the
readout hid in a `title`, which is a tooltip nobody waits a second for; it is
drawn now instead of spelled. `src/components/Spend.tsx`.

It opens on a dwell rather than on contact, because a heading is a band across
the top of its own rows and a pointer on its way to an agent crosses one every
time. It is out of the accessibility tree and it is suppressed for the whole of
a drag, when the rows it would cover are the targets being aimed at. Neither
costs anybody the number: the same figures are in the group's settings, behind
the gear beside the name, where the flow board already reports what every run
cost. A hover is a shortcut to a figure that has a home, not the only way to
reach one.

**How many are in a group is not in either heading either.** It was a digit
taking width from the name, and it is the third place the app says the same
number: the faces on a circle are seated by how many there are, one as a
portrait and six on a ring, and the tag under the pointer says it in words. A
number in the rail as well was a fourth thing on a line that could not hold
three.

The circles live in a column of their own at the sheet's left edge, and that
column is the second change here. They were a strip inside the rail: a wrapping row of
circles that fit four across, went to a second line at five and a third at nine.
It did not overflow and it did not scroll. It ate the rail's own height, so a
workspace with a dozen groups spent the top third of its agent list on the
navigation for it, and four was a hard wall nobody had chosen. Upright, the axis
is the one there is room on, and the groups that do not fit scroll instead of
folding.

Two things follow from the column that the strip could not buy. The groups are
reachable wherever the sheet is, including while the rail is inside one of
them, which is what lets a circle carry a permanent statement about the groups
nobody is looking at. And "which group am I in" stops being something the rail has
to answer, because the answer is a lit circle in a fixed place.

**The column does not stand open, and that is the third change.** Standing open
it charged the sheet four rem of its width for a choice most operators make a
few times a day, in front of the rail that is read constantly. So what is left in
the layout is a band of its own ground at the sheet's left edge (enough to say
there is something here, not enough to be a column) and the column slides out
over the rail when the pointer comes at it. Over rather than beside: nothing
reflows, the rail keeps its measure, and the gesture is the one somebody heading
for the left edge of the window is already making.

`src/lib/reach.ts` owns when, and it uses two thresholds rather than one. A
single line means the column closes at exactly the pixel that opens it, so a hand
resting at the boundary flickers it and the moment it starts to close the pointer
is inside the zone again. Coming within the zone opens it, going past the far
side of the column plus that same distance again closes it, and in between it is
left as it was. Neither number is written in the component: the zone is a box CSS
positions and sizes and nothing can click, and `reaches` reads its geometry, so
both distances are lengths in the one stylesheet at the operator's own interface
scale like every other length in the app.

The zone starts below the top of the window, and that is not fussiness. On macOS
the window's own close, minimize and zoom float over the top left corner, which
is this column: a zone that ran to the top would slide the groups out from under
the pointer every time somebody went to close the app.

Decided from the pointer rather than from `:hover` on a strip. A strip wide
enough to be aimed at is a strip laid over the left edge of every agent row
behind it, and a row that does nothing when it is clicked near its left side is a
worse bug than the one this fixes.

Two things bring the column out and neither of them is a click. Proximity; and
focus inside it, which is what makes the column reachable from the keyboard,
since a circle tabbed to inside a column nobody can see is a selection nobody can
read.

A drag brings it out for neither, and suspends the closing threshold instead. A
drop onto a circle is the one thing this column is load-bearing for, so a column
already reached for stays out until the row is dropped, wherever the hand goes in
between: one that slid away as the row was carried back across the app would take
the target with it half way through the gesture. It used to be held out for the
whole of every drag, whatever the pointer was doing, and that reads as a bug from
the other side of the window. The column comes out *over* the rail, so picking up
a row anywhere put the groups across the left edge of every row behind it, and
most drags are a reorder inside the rail aimed at exactly those rows. Opening is
proximity in both cases; only closing knows about the hand.

The circles are faces, and the name is beside them. A group is recognized by who
is in it long before its name is read, which is true and was never enough on its
own. The cafeteria is a copy machine with a fixed avatar and a fixed color per
preset, so two groups hired from the same counters draw the same faces in the
same colors, differing only by the few degrees of lean `lib/orb.ts` takes off an
agent id; and above six members every group draws the same six and a count. The
operator's way out was to click through the column reading names, which is the
navigation the column exists to replace.

So pointing at a circle names it, and says the two marks in words underneath.
The name is still not drawn *under* the circle: the column is four rem wide and
a name cut to fit that is a name nobody can read. It is laid over the app beside
the circle instead, which costs the column no width, the layout no reflow, and
can hold a name long enough to wrap rather than ellipse. `src/components/OrbTag.tsx`.

This is what `title` was already trying to do and could not. The native tooltip
waits about a second, so sweeping a column of twelve shows nothing; it never
appears on a keyboard focus, so the column was reachable by pointer only; and it
is suppressed for the whole of a drag, which is the one moment the circle is most
load-bearing, because dropping an agent onto an unnamed circle is how somebody
ends up in the wrong group. The tag opens on hover, on focus and during a drag.
`title` is kept for the operator who has stopped and is waiting for it.

The words under the name are `presenceNote`, which `presenceLabel` also composes
its sentence from. Two functions would be one circle described two ways, and a
tag saying "3 agents" under a label saying "working" is the version where only
one of them is right. The tag itself is out of the accessibility tree: the button
already says the same words as its own label, and drawn into the tree twice a
group is announced twice, the second time as text nobody can reach.

Both rail headings carry the full name on a `title` too. They ellipse whatever
does not fit, and after clicking a circle the heading is the only place the name
is drawn at all, so a group called "Customer research, EMEA" was two words and a
hyphen wherever the operator looked.

How the faces stand is the size of the group. One is a portrait, two stand side
by side, and three to six stand on a ring, so a strip of groups is a strip of
different badges and the number of people in each is legible before any single
face is. Every group of two or more used to draw the same square of four, which
made the circle read as the app's own mark rather than as these agents. The
seating is `src/lib/orb.ts`, in fractions of the ring rather than in pixels, and
it is sized against the ink instead of the box the ink is drawn in. Against two
numbers, since a creature is round and moves: `FORM.reach` is the furthest it
ever gets from its own center and is what has to stay inside the rim, and
`FORM.radius` is the body sitting still and is what two faces are spaced on.
`orb.test.ts` holds every ring to the geometry itself rather than to a number
copied out of it.

Six is where it stops. A seventh face is a smudge and it makes the six already
there smaller, so the rest are a count, hung off the rim rather than laid on it:
a ring with a seat in every quarter has nowhere inside it for an opaque chip
that is not somebody's face.

Each circle does two jobs, which is why it is a circle and not an item in a menu.
Clicking it opens the group. Dropping an agent on it puts the agent in the group,
so the shortest gesture for moving somebody between groups is the one that also
says which group, and it is on screen for the whole of the drag. A column makes
that gesture better rather than worse: the target never scrolls out from under
the hand, and pointer events cross a column boundary for free where HTML5 drag
and drop would not.

**The groups are arranged by hand, and a circle is its own handle.** Creation
order was the only order the column had, which is an order nobody chose and so
one nobody can learn. A circle
dragged along the column takes the place beside the circle it is let go over,
on the side read off the direction it traveled, which is `landsBefore` and the
same rule a row follows. `move_group` renumbers every group in one transaction
and answers with the order that now stands, which the window draws rather than
guessing at. A press is still a click until it travels five pixels, and one that
wobbles and lands back on its own circle asks for nothing and opens the group.

What a circle means as a target is decided by what is in the hand, and it is
drawn differently for that reason. An agent over a circle fills it, because the
agent goes *into* that group. A group over one gets the line a row gets, on the
side it would land, because it goes *next to* it; the line is in the circle's
own padding, since the list scrolls and so clips, and above the first circle is
the place most often aimed at. A group lands among the circles and nowhere else.
The rail's rows and sections are places for an agent, so a circle carried over
them is aimed at nothing and a release there moves nothing: a group let go over
a group's section would otherwise reorder the column by wherever the hand
stopped. Near either end of the column the list scrolls under the hand, the way
the rail does under a row, and that serves an agent aimed at a group off the end
as much as it serves a group.

The order is `rail_order` on the group, and it is the only order groups have.
The column, the rail's sections in the overview, the phone's picker and every
other list of groups read `list_groups`, so arranging the column arranges all of
them. That includes the fallback. An agent nobody placed, and the transcripts of
deleted agents whose group is deleted, go to the first group in the list, which
used to mean the oldest and now means the one the operator put first. A new
group lands at the bottom, and so does an imported one, whose file carries its
original's timestamp and no place: filed by that timestamp among circles
somebody arranged, it would look like the arrangement had moved.

**Clicking the group the rail is already inside does nothing, and that is the
whole of it.** It used to take the rail back out to the overview, which made
each circle a toggle: the natural way to open something is to click it twice
when the first click seems not to have landed, and that gesture went in and
straight back out again. Nothing in the column said which of the two states you
had ended in. The way out is a circle of its own at the top of the column, above
the rule, on screen for the whole of that gesture and for the whole of every
other one, so a circle does not also have to be its own way out.

**Which group that is, is a band and an edge, which is what the rail draws one
column over.** The row the current group sits on is filled with the accent's
ground and an ink bar is drawn down the window edge of it: the same two marks
`.agent-row` uses for the open channel, because it is the same question asked at
the other granularity. There was only ever the bar, and it was spelled
`--attention-wash`, which is the accent's *ground* rather than an ink: #fdeed9 over
a #eceae2 column and #33240e over a #0b0b0a one, 1.06 to 1 and 1.31 to 1. So the
one permanent statement in the app about where the operator is standing was
drawn in a color neither surface shows, on the column whose entire argument is
that "which group am I in" has an answer in a fixed place. Nothing caught it for
as long as the column has existed: the bar was in the document with the right
class on it the whole time, and no DOM assertion sees a color. `styles.test.ts`
holds it to three to one against the column it is drawn on, on both surfaces,
which is what WCAG asks of a mark that is not text. The band is deliberately not
held to the same floor. It is a wash under a row, which is what the rail does,
and a wash that met a text ratio would be a block of accent with faces on it.

**What the circle says, it says in two marks, and they are deliberately not
one.** A ring means somebody in this group is working, with no number on it,
because how many agents are mid-turn is not a thing anybody acts on. A count in
the corner is how many turns in this group are parked on the operator, and that
one is a number because three and one are different amounts of work and a dot
says neither. The same two states the menu bar's glyph already distinguishes:
that reports them for the workspace while the window is shut, and this reports
them per group while it is open. One rule, two granularities, one fold, in
`src/lib/presence.ts`. It is counted off the activity map rather than off the
pending requests, and the two agree by construction: an agent runs one turn at a
time and a turn parks on one request.

What is deliberately not there is unread. Discord's rail carries a dot for
messages you have not seen, and Guaca does not know which those are, because
nothing records what the operator has read. A dot derived from "this channel is
not the open one" would be lit on every group but one, forever. Unread is a
persisted per-channel marker and a migration, not a badge.

The column is still absent while there is one group, which is the state most
workspaces are in, and it is the same rule the strip had. A column offering a
choice of one is a drop target that cannot move anybody anywhere, and with one
group the rail *is* that group: every row of it is already on screen saying what
the badge would.

The group being managed in the sheet is stored separately from the open
conversation. Following a link to an agent keeps an already scoped sheet in that
agent's group; choosing a different management group leaves the conversation
in place.

Going back to All groups or moving an agent to a different group also keeps the
conversation open.

## Deleting a group deletes the agents in it, and the machines they were renting

One button, two calls. An empty group loses a row; a group with four agents in
it loses the four agents, their computers, their browsers and the profiles
holding those browsers' cookies. Which call a click makes is decided by the
roster, and the confirmation names the count before it is pressed.

It was two buttons, and the one for a populated group had exactly one outcome:
an error telling the operator to go and delete four agents by hand and come
back. That is not a refusal protecting anything. It is the work, described. An
operator winding a group down wants the group gone, and the half-finished state
that path produces is a group with one agent left in it and no reason to keep
that one either.

What a disband is not is a bigger *Start fresh*. A reset keeps the group and
takes what it accumulated; this takes the group. They sit next to each other and
only one of them is reversible in the sense that matters: a computer is rented
from a provider, and killing it is not a row in a table.

Each agent goes exactly as `delete_agent` sends one, through `retire_agent`,
which is why they are the same function. Transcripts stay readable, because a
delete at the scale of a group is not a different rule about history: a message
survives its author here for the same reason it does there. What is gone is
everything the agent held privately, which is its memory, its schedule, its
sign-ins and any standing permission the operator gave it.

The refusal that remains is the last group: at least one must exist. Everyone
can be deleted once another group exists. `Store::group_for_removal` asks that
question separately from the emptiness check, and the command asks it *first*: a disband
that killed four computers and then found the group could not go would have
spent the irreversible half of the work on a call that fails. Terminated agents
are not in the group it takes. Their existing deletion lifecycle is unchanged.

New agents without an explicit group, and retained agents from a deleted group,
use the oldest surviving group in the same order as the group list. Group
cleanup and the last-group check share one immediate transaction, so concurrent
deletions cannot each count the other group and leave none.

## A group's settings are the app's, with its own answer on top

Everything in the group editor except the name is an override, and blank means
inherit. That is why the boxes carry placeholders rather than values: an operator
has to be able to tell "this group uses the app's model" apart from "this group
pins that exact model", and an empty box that means two different things is a
setting nobody can read.

It is sectioned on the Settings shell for the same reason Settings is: a group
now decides who pays for its turns, which model answers them, how long a call may
take and how far a conversation may run, and one scroll put the name and the
delete button a page apart. The state lives in the shell, so changing section
cannot discard a half-typed endpoint. Connectors and Secrets are disabled
until the group exists, because a sign-in and a credential both have to belong
to something.

The plugins section holds two decisions, not one. Connecting is the group's
sign-in; under each connected row is who in the group may use it, which is every
agent until an operator says otherwise. It is written the moment it is clicked,
like the Connect and Disconnect buttons above it: a draft nobody submitted
would be a permission the operator believes they granted. The reasoning is in
`docs/PLUGINS.md`; what the panel owes the operator is the sentence saying who
a plugin is currently offered to, including the honest one for a plugin
narrowed to nobody, which is otherwise indistinguishable from a working row.

The foot follows from that. A Save under a panel that has already written what it
was told is a button offering to save work that is saved, beside a Cancel
implying it could be taken back, and both sit there at the moment the operator is
deciding whether the plugin they just connected went through. So the Save is
drawn while something is genuinely waiting for it — a name, a provider, a limit,
a key that was typed — and the button next to it says Close rather than Cancel
when there is nothing to cancel. It is read across the whole dialog rather than
the open section, for the reason the state lives in the shell: an endpoint typed
on Provider is still unsaved while the operator is on Plugins, and a Save that
went missing on the way past is how it would get lost. A group that does not
exist yet is always waiting, because there is nothing to compare it with and
Create is the only way out that leaves one behind.

Three rows say who pays, and the first is "follow the app settings", which is
where every group starts. The second is the ChatGPT subscription, and the group
editor cannot sign in: there is one sign-in on this machine, it is performed in
Settings, and what a group chooses is whether to spend it. The rest is the same
preset list Settings draws, from the same file, because an endpoint that is off
by a path segment fails the same way whoever typed it.

Two model fields, not one, and only the one belonging to the resolved provider
is on screen at a time. A model belongs to a provider, which has disjoint names
from the other and will not accept them, so a group that tries the subscription for
an hour and moves back has to find its endpoint model where it left it. Test
connection is here for the same reason it is in Settings, and it sends what is on
screen resolved over the app settings, which is what the next turn would do.

Secrets is a separate section. It replaces the credential block under Plugins
and adds explicit agent selection, value replacement and revocation. New secrets
start with nobody selected. Values are write-only and changes are saved within
that panel, independently of the group's settings. `docs/SECRETS.md` describes
where they are supplied and the limits of the process boundary.

## The flow board is analysis, so it is in a group's settings

Who spoke to whom, in what order, what set a run off and what the run cost. It
is drawn as a sequence diagram cut into runs, newest first, and the reasoning
for that shape is in `src/components/ActivityFlow.tsx` and has not changed.
Where it lives has.

It was a channel at the top of the rail, under the wordmark and one row above
the search box: the first thing in the app after Guaca's own name, and one of
the least pressed things in it. That placement is a claim about how often
somebody wants it, and the claim was wrong. Nobody opens this board on the way
past. They open it having decided to look into something — why a run went round
four times, which agent started a cascade, what a Tuesday cost — and an entry in
the primary navigation for a thing you arrive at deliberately is entry that
every other thing in the rail pays for.

So it is a pane in the group editor, beside the group's provider and limits, and
`ACTIVITY_CHANNEL` is gone. That last part is most of the value. A board
addressed as a channel meant every function that took a channel took a value
that was not an agent, and seven of them carried a branch for it: which group the
rail follows, whether the open channel survives going inside a group, what
`loadChannel` reads, what a fallback selects, and what `messageAppended` and
`channelsCleared` maintain. A channel is an agent again.

It is one group's traffic, and scoped in SQL rather than filtered after the read.
The board is the newest four hundred messages, so a workspace where one busy
group fills that window would hand a quiet group a board with nothing on it and no
way to tell that apart from a group that has never spoken. The channel is the
scope because agents in different groups cannot message each other: every
message is filed under an agent, and that agent's group is the run's.

Read when the pane is opened rather than held in the store, which is the same
decision one more time. The store maintained a second copy of every arriving
message against a board nobody had necessarily ever opened. A board somebody
opens deliberately can afford one read at the moment they open it, and it does
not follow the conversation afterward: a board that reshuffles under a reader is
one they lose their place in, and what they came to read has already happened.

## Pinning is the head of a group, and nothing else

It does not bump the card version, because the version is how a peer notices a
card changed under it and nothing a peer can read has. `railOrder` is the same
kind of fact and is kept the same way, and both live on the agent rather than in
a preferences blob because they have to die with it: a name is free to reuse the
moment an agent is deleted, and whoever takes it next must not inherit a pin or a
place. A pinned agent is still in its group in every other sense: same wall, same
bill, same peers, and counted in the group it heads.

The pins used to be a section of their own, above the groups and spanning them.
That made a pin the one arrangement that came undone on the way into the group it
was arranging: inside a group the rail draws that group and nothing else, so the
section holding the row was not on screen, and pinning something while looking at
the list it was in moved nothing until the operator went back out to the
overview. A pin is a band at the head of a group now, drawn wherever that group is
drawn, which is both views and the same order in each.

The band is why the row that a drag lands on decides both things: the group it
joins, and whether it is pinned. Dropping onto a pinned row pins the dragged
agent, dropping below the band unpins it, and dropping on a group says nothing
about the band and therefore changes nothing about it. A pin is a standing
instruction about one agent, and moving somebody between groups is not a decision
to drop it.

The mark on the row is load-bearing. A group whose pin is also the row the
operator arranged at the top looks exactly like a pin that did nothing, and being
first is not a state anything on screen can say by itself.

An agent is drawn once, wherever it is drawn: two rows for one agent would be two
nodes in `Sidebar`'s `rowRefs`, and the wire would have to pick one to throw a
message at.

## The corner is the icon's pair, and the name is out when it is worth reading

The rail used to open on `GUACA` in tracked capitals, on a row of its own under
the window's buttons. It was the section heads' type in the section heads'
tracking, so it read as one more label in the chrome rather than as the thing
the chrome belongs to, and it cost the column 45 pixels: the row was 33 tall
under Tailwind's line height, plus its padding, for a word nobody reads after
the second day.

So the row is gone, and the corner is the icon. The two creatures from the
app's icon stand in the strip at the head of the Groups sheet, with the plus at
the other end of it, and the group starts 45 pixels higher. On a Mac window the
strip is inset by `--space-lights`, in pixels because the buttons are the
operating system's and do not scale with the interface. The top bar is inset
the same way, and for the same buttons; nothing else is.

The name is on screen for the first few seconds after the corner is drawn and
while the pointer is on it. The corner is mounted with the sheet, so the
performance starts when the sheet opens, not when the app does. On launch the pair arrive one at a time, look at
each other, one throws something and the other catches it, the name writes in
beside them and both turn to the operator; at `HOLD` the name folds back into
them. That is four seconds of the product doing what it is for, which is the
only argument for a performance in an app somebody opens every morning, and it
is why the performance is not interrupted by the pointer or by anything the
app says. Afterwards they are ordinary creatures on the avatars' own clock,
finding each other every eleven seconds and trading something every third
time.

The name is set the way the drawn wordmark sets it — lowercase, in the display
face — because the corner and the wordmark are one name in one shape at two
distances. `design/wordmarks/eye-contact.svg` draws `guaca` from circles and one
round stroke, each a's bowl an eye with a pupil in it, and the two a's look at
each other: agents talking to agents, which is what the icon says with two
rings. The corner is that word awake. Its pair are the wordmark's two, drawn by
the same code as every agent in the rail, and they do the thing the wordmark
cannot: they arrive, trade something and turn to whoever is looking. The pupils
in the SVG follow the pointer on the comparison page for the same reason.

**They report one thing.** A turn parked on the operator turns the first of
them `blocked`, which is the face every agent in the rail makes for the same
reason and the one amber mark in it. The prototype also flinched at a message
landing, thought while agents worked and dozed through a quiet hour, and every
one of those already has a place: the rows, the tally, the For you count. A
corner that echoed them would be a second tally in a place nobody reads as
one, and an ink creature with an amber badge is the one state worth the
corner's attention because it is the one the operator has to act on.

They are drawn by `AgentAvatar` like every other creature, through the one
prop an agent never needs: `gaze`, a look in any direction, which is how they
look at each other and at the pointer. `lib/brand.ts` is a pure function of the
seconds since launch that says what each of them is doing and when that next
changes, so the corner renders at the beats and at nothing in between, and its
suite asserts that no change falls between two of them. Reduced motion skips
the performance entirely: the pair are there and at rest, and the name is out
while the pointer is.

## The icon is two rings, and the wordmark is the icon with its name

The app icon is Twin Orbit: two rings that really interlock, one in ink and one
in emerald, on a dark tile. Two agents working as one is what the app is for,
and the crossing says it: the ink ring passes over the emerald one at the top
and under it at the bottom, with a clear gap either side of each crossing, so
the over-under reads at 16 pixels rather than smudging into a figure eight.
The creature tile it replaces said the same thing with two bodies, but only at
dock size.

`scripts/make-icon.py` owns the geometry, on a 32-unit grid: `ORBIT` names the
radius, the stroke, how far apart the two centers sit and the clearance at a
crossing, and `orbit_arcs()` solves where each ring is cut. The tile is drawn in
the dark block's tokens: `--ground` for the tile, `--rule-hard` for its last
`RIM`, `--text` for the ink ring and `--ok` for the emerald one, so a theme that
re-solves the dark surface redraws the icon. The tile stays dark on a light
desktop because the mark was chosen on one, and the rim keeps its edge on a
dark dock.

**The menu bar is unchanged.** `scripts/make-tray.py` still imports the creature
from `make-icon.py`: its glyphs are black template images and one warm red,
because the menu bar is the one surface in this app that is both light and dark
at the user's whim, and the rings are a later change there.

`design/wordmarks/twin-orbit.svg` is the same claim written out: the rings, then
`guaca` in Inter at 650, converted to outlines by `design/wordmarks/wordmarks.py`
so it never depends on a font being installed. It imports `make-icon.py` for the
rings rather than redrawing them, and also writes the rings alone
(`twin-orbit.mark.svg`), the tile (`twin-orbit.tile.svg`, copied to
`assets/app-icon.svg`) and a dark cut of each. It leads the README in both
surfaces through a `<picture>`, and guaca.bot ships the same file. The earlier
prototypes it was compared with, cut from `--font-read`, stay on the page as the
record, and it rebuilds from a clean checkout with `./design/wordmarks/make.sh`.

**Both marks are held to the scripts that draw them.** `scripts/check-icons.py`,
which the gate runs as `./scripts/ci.sh assets`, regenerates the app icon and the
three glyphs into a temp directory and fails on a byte of difference, naming the
file and the command that rewrites it. Without it, a mark edited without running
its script looked right on the machine of whoever edited it: the icons are
compiled into the binary, and nothing else in the repo can see them change.
`scripts/make-icons.sh` is that command, and it sorts `icon.icns`'s chunks,
which `tauri icon` packs by walking a map and therefore in a different order on
every run. A reader finds a chunk by its type rather than by where it stands, so
sorting costs nothing and leaves an artifact that only changes when the drawing
does.

The wordmarks are held the same way. `wordmarks.py` reads its colors from the
two token blocks in `src/styles.css` (the rail's ground, edge, raised, text and
muted, `--attention` for the bubble and `--ok` for the emerald ring), and exits
naming any one it cannot find. `scripts/check-wordmarks.py` runs `make.sh` into a temp directory and
fails on a byte of difference, so a theme that re-solves the rail fails the gate
until the marks are drawn again. `make.sh` reaches fontTools through `uv`, or
through `pipx run uv` on a machine that has only pipx.

## Making something is one plus, at the head of the sidebar

The rail's footer used to carry four rows: the cafeteria, a new agent, a new
group, and settings. Two of those are places you go and two are things you make,
and the two kinds sat together because the footer was where there was room. It
also grew by a row every time something new became makeable, which is a footer
that gets worse as the app gets better.

Now there is one plus, `NewMenu`, and it lists what can be made. It is at the
head of the sidebar between Search and Settings, and the same menu heads the
Groups sheet beside the icon's pair. The cafeteria is on it too, though
it spent a while in the footer as a place: nothing is ever left in it, and an
operator goes in to come out with agents, so what it is for is making them.

It spent a release at the end of the channel header instead, on the argument
that the rail is a list of agents and making one is about none of them. That is
the wrong half of the argument: an agent is a row in a list and a group is a
heading in it, so the list is where somebody looks to add one, and a plus glyph
at the far right of the reading column, beside the agent's own actions menu, is
not somewhere anybody looks at all. The channel header was also the one place
the plus could not be drawn on an empty workspace, because there is no channel
open to hang a header on, and that is the state where making an agent is the
only thing left to do. The window's actions are drawn whatever is open,
including nothing: at the head of the sidebar beside a conversation, and in the
top row when there is no sidebar. The first run is the one exception, since
nothing they open is any use before the first agent.

It is the shared menu, so it closes on Escape, on a click that lands away from
it, and on anything that moves the button underneath it. The listeners are bound
by name rather than as inline arrows, which is not a style point: `removeEventListener`
matches by reference, so two arrows leave a listener behind on every open.

## The places are at the foot of the sidebar, and at the foot of the sheet

Artifacts, Calendar and For you: the things in the app an operator goes to
rather than makes, and which are not agent conversations. The sidebar's foot, a
nav named "Places", draws For you with its count, `forYouCount` in
`lib/store.ts`, which the sheet's foot reads too, so the two never disagree
about it. It is the one place in the sidebar that says a question is waiting.
Beside it is one menu, More, which holds Artifacts, Calendar, the Groups sheet,
quick actions, the host and the keyboard shortcuts. Artifacts, Calendar and the
Groups sheet are in the command menu too. The host label comes back into the
foot on its own while it needs the owner: a host on another build, or one that
has stopped answering. `scripts/verify.py moved` opens each of them.

The Groups sheet keeps its own foot of four: For you with the same count,
Calendar with today's weekday, Artifacts, and Settings. It was a stack of links,
one row each, and it grew the way the plus's argument said it would: the
cafeteria and settings, then the calendar, then artifacts, until the footer
took a fifth of the column's height from the agents it sits under. A row is the
unit that let it, because a row costs nothing to add and the column pays for
it. A cell in a row is shared width, so another place has to be argued for
against the ones already there rather than slipped in under them.

The weekday is the one thing the calendar can say before it is opened.
Artifacts and Settings say nothing: neither has a state the operator needs
before opening it, and a number in a list is a claim on attention that has to
earn it like any other interruption.

Settings is last, and named *App settings* to anything that reads the label
rather than the position, because a group's own settings are a gear at the top
of the same column. A phone hides it there, since the top bar's Settings is
always on screen.

## A first task comes before a first group

A new workspace starts with a brief, a provider connection, and a review of one
recommended agent. The task choices copy existing cafeteria presets without
changing their prompts, and the operator can still open the cafeteria or create
an agent by hand once the host is up.

The steps do not wait for the host. On a first launch, choosing On this Mac
starts the host and opens the steps at once, with one line above them saying
what the host is doing (setting up, downloading, starting, connecting) and for
how long; the image download alone can take minutes, and that time used to be
spent watching it. `HostComing` in `HostSetup.tsx` owns the start and draws
the line, and `Onboarding` draws the steps without a host. Start task pressed
before the host answers queues: the button says what it waits for, Don't start
yet takes it back, and the task starts by itself once the host is up, so
nothing has to be pressed twice. A failed download or start says so in place of
that line, with Try again and Choose another host, and keeps the brief, the
step and the provider choice; a retry starts the same queued task.

Credentials still belong to the host, not to a welcome page. Before the host
exists, what the person enters is held by `holdStart` in `lib/onboarding.ts`,
in this window's memory only: never in local storage, never on disk. When the
host answers, the held key is tested and stored there by the same two calls
Test and continue makes, and only then does a queued task start; a key the
test refuses brings back the provider step with the key in place and the
reason at the field. A ChatGPT or Claude plan can be chosen early, but its
sign-in is run by the host, so it waits: the card says so, and once the host is
up the provider step asks for the sign-in and the queued task starts right
after it. The pickup of a sign-in this Mac already has is offered only once
there is a host to ask.

A held key is used only by a first run. When the host that answers already has
a workspace and nothing was queued, the steps do not open there, so the key
would otherwise sit in the window's memory with nothing left to send it.
`App` drops what is held as soon as it knows the first run is not happening,
never sends the key to that host, whose settings are its own, and says in a
banner that the key was not used and not saved.

The brief stays on this device, scoped to the host, while the operator connects
AI or reloads the window. No credential is part of that draft. Connecting a
provider does not create an agent or send a message: only Start task does both.
Once created, the agent's id stays with the draft so a failed send does not hire
another one. A confirmed send is remembered before the channel is opened, so a
failed channel read cannot resend it. After an uncertain send, the operator can
check the conversation before explicitly trying again. Recovery stays mounted
above that conversation, with a way back to the saved brief and an explicit
confirmation that it was delivered. A failed local save keeps the latest state
in memory, warns the operator, and guards reload until saving works again.
The runtime still owns
every agent and turn; the first-run page only forwards the operator's intent.

A suggested task hires one agent, the specialist the brief needs, and its brief
names no colleague. The first result is the one a new person waits for, and a
coordinator that fans out waits on every colleague's model call and on its own
again to put the answers together: five calls and four messages between agents
before anything lands, at best. Alone in a fresh workspace the agent has nobody
to message, so a single answer is a fact of the roster rather than a request in
the prompt, and the presets are not touched to get it. The coordinator is not
the one hired first: its preset prefers delegating and keeps its own replies to
two sentences, which alone is a stub. A task in the person's own words still
hires the group of three, because sorting an unknown brief between colleagues
is the coordinator's job.

The rest of the group is offered after the result, not before it. Once the
first agent's run has ended in a result, one line under it in that conversation
says who would join and what they would add, with Bring them in and Not now. It
is not a notification, a question or a dialog, and it is not drawn while the
agent is working. Bring them in hires the coordinator and the other colleague
into the same group under one key, then sends the coordinator a deeper pass that
quotes the first brief and asks both colleagues at once; the key is saved before
the hire, so a lost reply or a reload retries the same hire and the same message
instead of adding more. Not now forgets the offer on this device. The offer
lives beside the draft, scoped to the host, and `CrewOffer.test.tsx` covers it.
A Start queued while the host came up is the same Start once it fires: it hires
the one agent and leaves the same offer.

Two things on that page say what they are doing rather than leaving it to be
worked out. Continue cannot be pressed with an empty brief, so the row beside it
carries the reason — pick one of the tasks, or write your own — and the button is
described by that sentence, because a dead primary button is the first thing this
app does to a stranger. And the second step offers the Claude plan beside the
ChatGPT subscription and the API key rather than inside Advanced options, which
read as "for experts" in front of an option that costs nothing more to the people
most likely to already have it. A host without the Claude program is a sentence
on that card rather than a card that is not there: `claude_program` is asked when
the step mounts, and the card says either that the program is missing and how to
install it, or that this deployment does not offer it.

The plans come first and say so: a line under the heading tells someone who
already pays for ChatGPT or Claude to sign in with that plan and skip the key,
and before the host is up it adds that the sign-in starts once the host is
ready while a key can go in now. Getting a key was the slowest part of a first
run, minutes spent outside the app with nothing pointing the way, so under the
key field a preset that names its key page (`keyPage` in `lib/providers.ts`)
has a Get a key link and at most three steps. The link opens that page in the
system browser and the app fetches nothing itself. Only OpenRouter and OpenAI
name one, because those are the two the card offers and the two whose pages
were checked; a custom endpoint has none, and a saved key hides it.

Start task names the group it hires into for the task, before hiring: Research,
Planning or Writing, and My group for a task in the person's own words. The
group a fresh workspace holds is the one the migrations seed, called Everyone,
and every header said Everyone about a group hired for one decision.
Only a group with nobody in it is renamed, and a rename that fails stops Start
before anyone is hired, so a retry renames and hires in the same order.

Opening Advanced options makes that step taller than the pane, and the actions
are the last thing in it, so they were at y=1001 in a 900px window — reachable
only by scrolling a bar a Mac draws as an overlay that is not there until you
scroll. They are held to the bottom of the pane now. The one screen that decides
whether the product works is the one that must not have a hidden next step.
For the same reason, Test and continue, a sign-in this Mac already has, and
Start task say why they failed inside that bar, after the buttons, as an alert,
and a Start stopped because this device could not save the draft says so there
too. A message placed above a bar held to the bottom of the pane lands under
the bar once the step is taller than the pane: a failed Start task did, at 1280
by 820, and looked like a button that did nothing. In a window 45rem tall or
less the steps sit closer together and the brief is three control heights
tall, so the Start step's agents, what each is for and the brief
clear the bar at 900 by 700. The bar is painted with the page's own ground, so it reads as the
foot of the step rather than a slab over it.

While the first run is on screen, the window shows the steps only. The
sidebar, its places and the window's actions have nothing to offer before there
is an agent, so they are not drawn until the first run ends; on a Mac an empty
top row stays as the drag region and the traffic lights' clearance. Each step puts focus on
the first control a person uses there: the first task, the chosen way to pay
(or the first sign-in this Mac already has), and Start task.

A rejected key is the one failure said at a field rather than in the bar: a
401 from the endpoint comes back as `keyRejected` instead of `inference`, and
the key field says in one sentence which provider refused it and what to do,
marks itself invalid, takes the focus, and clears as soon as the key is
retyped. A 403 stays `inference`, because it is as often a region or a
permission as a key. An endpoint that does not answer comes back as
`endpointUnreachable` and is named, with what to check. A Guaca host that
cannot be reached is said as that, in plain words, at Test and continue and at
Start task, rather than as the transport's address.

`Onboarding.test.tsx` covers that handoff and recovery, and the steps and
queued start before the host exists, `OnboardingProvider.test.tsx` covers
connection failures and the provider step without a host, `HostSetup.test.tsx`
covers the steps during a download and a failed one, and `lib/onboarding.test.ts`
holds the host boundary around the saved brief and the memory-only hold. Existing workspaces and emptied groups keep their normal
workspace view.

## The cafeteria is a copy machine, not a registry

Twenty-one agents written out once, well, so that a new workspace is a few
clicks rather than an afternoon of typing. They are named after jobs rather than
functions: "Chief of Staff" and "Paralegal", not "Manager" and "Reviewer". A
role carries duties and refusals a function label does not, so the operator does
not have to supply them in the prompt, which is the work this removes. Titles
are capped at three words because peers resolve each other by whole name and the
composer's `@` typeahead gives up after two spaces, so a longer title is an
agent nobody can delegate to.

The six counters are the departments of a small software company, and the set is
chosen against one test: a group assembled from it can take a change the whole
way without the operator writing a prompt. Somebody decides what to build,
somebody draws it, somebody writes it, somebody reviews it, somebody ships it
and watches it, somebody documents it, somebody tells the market. A gap in that
chain is exactly the prompt an operator ends up writing by hand. That is why
design, reliability, security and growth are hires of their own rather than
duties folded into the engineer and the marketer: an agent doing five jobs has
no refusals, and the refusals are most of what a role is.

Product and engineering used to be one counter, and nine cards under one heading
is a wall rather than a menu. They are two now, because they answer different
questions: what to build is decided at the first and settled at the second.

The catalog cannot grow past the character cast, and that is a rule rather than
an accident. A group is whatever subset the operator ticked, so two presets
sharing a character are two agents that look the same in one rail. A new preset
is a new row in `avatars/catalog.ts` or it is not a preset, and
`lib/cafeteria.test.ts` is where that is enforced. Since the cast is five
silhouettes told apart further by the resting lump and the set of the eyes, a
new character is a row of numbers rather than a drawing: `docs/CHARACTERS.md`.

A hire copies the preset's fields into an ordinary `AgentDraft` and forgets
where they came from: there is no preset id on
the card, nothing joins back to `lib/cafeteria.ts`, and an agent hired yesterday
does not change when the catalog does. That is what stops a UI file from
becoming a schema the database has to agree with, and it is the reason there is
no "update from preset" anywhere.

A preset's model is deliberately blank, which means inherit. Writing the app
default in at hire time is the obvious thing and it is wrong: it pins every
hired agent to the app model and silently ignores a group that chose its own
endpoint, which is exactly what a group-level model exists to express.

A hired group lands under the arrangement, not inside it, in the order it was
picked. The batch reads the bottom of the rail once inside its transaction and
hands out consecutive slots: asking per agent would give all of them the same
answer, because none is written until the commit, and the rail would then order
a group by the tiebreak rather than by what the operator chose. See *The rail is
arranged by hand* above for what those slots are.

`hire_agents` takes the batch rather than the UI looping `create_agent`, for
two reasons that both bite at four agents and up. Every create emits
`AgentsChanged` and the rail answers each by re-reading the whole roster. And
names are unique per group, so a batch has to be settled against the roster
*and* against itself: two `Researcher`s picked in one go are both free until the
first one is written. `domain::agent::hire_names` does that in the same place
`copy_name` already lived, so the app has one rule for a name somebody else is
holding instead of two that can disagree.

The catalog is content with a test, `lib/cafeteria.test.ts`, holding it to the
avatar and accent catalogs and to what `AgentDraft::validate` will accept. The
rule that is not mechanically checkable is the one that matters most: every
preset prompt states a stopping condition. A prompt without one makes a group
that talks to itself, no automated suite can see it, and the evals are what
catch it. Run `./scripts/evals.sh` after touching a preset.

## Deleting an agent is a thirty-day hold, and the compost is where it waits

Deleting used to be one act. The click killed the computer, destroyed the
browser and the profile holding its cookies, removed the memory the agent had
spent months writing, deleted the schedule, the working notes, the sign-ins and
every standing permission the operator had given it, and marked the row
terminated. All of that behind one menu item, with nothing between the press and
the loss but a confirmation. There was no way back and nothing on screen said
there had been.

So the destructive half waits thirty days. What a delete does now is stamp the
row and stop the actor: the agent is out of the rail, out of the directory,
unreachable by any peer, and everything it held privately is exactly where it
was. `Runtime::discard_agent` is the first half, `Runtime::purge_agent` is the
second, and the thirty days between them are the feature.

**It is a column, not a fourth lifecycle.** An agent in the compost is
`Terminated`, which is what every other part of the store has always meant by
deleted, and `discarded_at` is what says it can still come back. That is not
timidity about the type: there are fifteen queries in this app that ask
`lifecycle <> 'terminated'` and every one of them is still asking exactly the
right question, including the partial unique index that frees the name. A
fourth state would have been fifteen places to remember, each failing silently
in a different way — a composted agent in a directory listing, in a group count,
in a disband, in the roster a peer is told to ask. `NULL` in the column is both
ends of the wait: an agent nobody deleted and one whose thirty days are over.
The lifecycle tells those apart.

**A restore comes back paused, and may come back renamed.** Paused because the
wait is what makes it a different question from unpausing: an agent restored
three weeks on returns to a schedule that has been coming due every morning
without it and to peers that carried on, so starting it is a decision the
operator takes on a row that is already drawn as stopped. Renamed because
throwing an agent out frees its name at once — that is the whole point of the
partial index — so the group may have hired somebody into it since, and
`copy_name` settles it exactly as a duplicate does. Refusing the restore instead
would show the operator a unique-index violation for a button whose job is to
succeed.

**The machines are released, not destroyed, and the sweep has to know that.** A
sandbox is put to sleep and keeps its disk, because that disk holds the accounts
the operator signed it in to and nothing else can sign them in again; a browser
is closed, which is what writes its cookies back to the profile. Both are what a
restore has to find. `claimed_sandboxes` therefore counts a composted agent as
holding its machine, which is the one exception to "only a live agent holds a
claim": swept on the old rule, that machine would be killed inside the minute
and a restore three weeks later would hand back an agent signed in to nothing.

**Nothing about the transcript changes.** What an agent said stays readable in
every channel it said it in, through the hold and after the sweep, for the
reason it always did: hard-deleting punches holes in transcripts that had
nothing to do with this agent. What goes at the end is what the agent held
privately.

**A disband does not use the compost.** Deleting a group takes the place a
restore would come back to: `delete_group` files whatever is left under the
oldest surviving group, so a composted agent would be offered a restore into a
group that no longer exists, holding sign-ins belonging to a group whose credentials went
with it. A disband purges each agent outright and its confirmation names the
count, which is what makes it the irreversible one on screen as well as in the
code. See *Deleting a group deletes the agents in it* above.

**The sweep is its own loop, and runs hourly.** Not a third statement in the
scheduler's: a routine is late by however long the tick is, so that one is paced
in seconds, and a thirty-day deadline is not made better by being met to the
second. It also makes provider calls when it finds something, which a schedule
sweep should never wait behind. Swept once before the first wait, so an app left
closed for a month empties on the next launch rather than an hour into it.

Compost is a pane in app settings. It is available even when empty and stays
out of the sidebar and the Groups sheet. Each deleted agent has a countdown and controls to
restore it or delete it permanently. The pane says once what is still held:
memory, working notes, schedule and sign-ins. An empty list says there are no
deleted agents. Restoring selects the agent's channel and keeps settings open,
so staged settings edits survive while the operator works through the list.

`COMPOST_DAYS` lives in `domain/agent.rs` and `Compost.test.tsx` reads it out of
the Rust rather than restating it. The panel draws a countdown to the moment an
operator's memory is deleted, nothing else in the build compares the two sides,
and a mirror that has drifted is a promise the app does not keep. Same rule, and
the same reason, as the memory cap.

## The model field suggests three, and is still a text box

The agent profile names the provider inherited from its group, resolving the
group's choice over the app's. New agents leave their model blank, which means
use the group default. Opening a profile never copies that default into an
override. Changing groups updates the provider and inherited model immediately.
An agent keeps one override per provider, as a group does, and the control on
screen is the paying provider's: a ChatGPT choice and an endpoint slug are each
kept while the other provider pays, never shown in its control and never sent
to it.

On ChatGPT the field is the same account-backed selector used in Settings and
the group editor, with a first row that says "Use group default" and names that
model. A saved override missing from the live catalog stays selected and is
identified as unlisted; neither discovery nor its failure changes the draft.
On Claude there is no model control: the profile explains that Claude controls
the model and keeps any saved override for switching back.

On a compatible endpoint, an agent's model is any slug that endpoint accepts.
The field names the endpoint and offers a reset to the group default. Somebody
who has just decided they want an agent that reads contracts is looking at a blank box with
no way to find out what to put in it. Under the box are three models, and
pressing one fills the box in. It is the same edit as typing: nothing is saved
by it, and nothing about the field changed.

Deriving what the agent is for is a keyword scan over the name, the skills and
the instructions, in `src/lib/roles.ts`. Not a model call: it runs on every
keystroke in three fields, it would cost money and a round trip to answer a
question a keyword answers, and it would answer it differently on two openings
of the same dialog. It is also the one place a wrong answer is invisible, since
an operator cannot tell a considered "marketing" from a guessed one. Keywords
are free, the same twice, and wrong in ways a person can see and ignore.

Saying nothing is the common answer and not a failure. OpenRouter classifies
traffic into twelve use cases and most agents are none of them: a Manager, a
Router, an Inbox. There is a floor under the evidence and a tie is not a winner,
because an agent described as equally legal and financial has no single best
model, and a confident wrong suggestion is what teaches an operator to ignore
the right ones. Sales is the one word bent to fit: OpenRouter ranks nothing for
it, and an agent called Sales is the second thing anybody builds here, so sales
vocabulary scores into marketing rather than into silence.

Nothing is offered unless OpenRouter is what pays for that agent's turns,
resolved group over app the way the backend resolves it. A slug only means
something at the endpoint it was ranked at, and `anthropic/claude-opus-5` put
into a field pointed at `api.openai.com` is a refusal by name on the next turn,
an hour after the button was pressed and with nothing connecting the two.

The order is not the one OpenRouter returns by default, and that is the whole
design. Its default is how many tokens it routed to each model for that kind of
work, which is bulk traffic: the same cheap high-throughput model tops eleven of
the twelve, so a picker built on it suggests one model for every agent while
claiming a different reason each time. So the use case chooses the pool, the
models people actually send that work to, and capability orders the pool. Every
row carries its price, because capability ordering ignores price and the most
capable model in a pool is regularly the dearest thing in it: a one-click swap
that hid the number would be a one-click way to make every turn forty times
dearer. `commands/catalog.rs` has the rest, including why the twelve are checked
before a request is spent rather than after.

## A duplicate copies the card and nothing an agent went and did

Look, model, skills and instructions; not the sandbox, the memory, the schedule,
the accounts or the transcript. Two agents holding one sandbox id is two agents
on one machine, and a copy that inherited a routine would double a standing
commitment nobody asked to double.

## Command K searches the workspace, and Command F finds messages and files

The workspace is held in two places, so it is matched in two: messages, files,
links and routines are in SQLite and are matched there, while agents and groups
are already in the webview's store to draw the sidebar and actions are not stored
anywhere at all. Reading the transcript into the renderer to search it would
copy the database across IPC on every keystroke. Command K searches local
actions immediately and adds saved results once the host answers. Those
results do not take the selection away from a command or a draft. Command F
uses the same lookup, shows only messages and files, and never runs a command.
A file and a link are the same rows as the messages read from a different
angle, which is why one scan produces all three.

## A search hit that opens the wrong part of a channel is a search that failed

A transcript is read as "the newest three hundred", and a hit from last month is
not in that window. `channel_messages` takes a `through` so the window reaches
back to the message being opened, bounded at a thousand; past that the operator
lands in the right channel at its newest end. Anything that jumps to a message
goes through `openMessage` rather than `select`.

## Settings is a nav and a pane, because it stopped being one subject

Permissions holds the operator's allow and block rules; a group's Permissions section also
shows workspace rules read-only. A rule-approved call keeps its rule wording in the transcript
and does not fold into a burst. Rules act on declared request facts, not on connector calls.

An endpoint, a set of limits, a machine's credentials, how large the window
draws and what is allowed to interrupt you are five different questions, and one
scroll made the operator read all five to change one. So it is a nav and a pane,
and it is a page in the window rather than a sheet over it, built like an
agent's page: the top bar's back control is named for where
it was opened from and returns there, and Escape and Command-comma do the same
and give the focus back to whatever had it. The nav is a left column of compact
rows that fits a 900 by 700 window without scrolling, and each pane scrolls on
its own beside it with Save pinned under it while there is something to save.
Leaving the page any way at all keeps an unsaved draft for the next visit.

It has grown to a dozen panes since, one per subsystem that arrived with
something the operator sets: the workspace a window shows, the skills on this
machine, the compost. Each is a subject of its own, and the nav is what makes a
twelfth free to add; the cost is paid when one is not a subject, which is why a
new pane has to argue it is one rather than a field that belongs in an existing
one.

The nav is a tab list and is reached the way one is: it is a single Tab stop on
the open section, the arrow keys, Home and End move through it and open what
they land on, and Tab goes on into the open pane. When every section was its own
stop, reaching Appearance from the keyboard took eight Tabs.

Two of those panes are defaults rather than orders. Whatever Provider and Limits
say is what a group falls back to, and a group that answers for itself is not
affected by either. What stays app-wide is what is genuinely one of: the
operator's name, the machine and browser accounts, and everything about how the
app looks and when it may interrupt.

One of them is optional in a way none of the others are. Account is the only
pane that talks to a service Guaca's author runs, and an install that never
opens it never sends that service a request: both of its reads happen when the
pane is opened rather than at startup. That is the shape the feature has to keep.
Most people will never sign in, everything else in the app works identically
either way, and the pane says so in its first sentence rather than leaving an
operator to work out whether they are missing something. What signing in buys is
one thing that genuinely cannot be done from here: an OAuth client for a service
that will only issue programmatic access to a registered application. A client
secret shipped inside an open-source download is not a secret, so the client has
to live somewhere else or not exist. `docs/ACCOUNT.md` is the long version.

Every value lives in the shell rather than in the pane that draws it, and that is
not tidiness. The shell is unmounted when the dialog closes, so a pane holding
its own state would discard it on every section change: typing an endpoint,
glancing at Limits and coming back would silently lose the endpoint. Save stays
in the foot for the same reason it used to be at the bottom of the one column —
it acts on the whole panel, not on the section that happens to be open — and it
still does not close, because the point of Test is to press it next. Test is not
beside it: it reads the endpoint, the key and the model, acts on none of the
other eight sections, and sits in the pane those three are in.

What the foot does not do is offer a Save when nothing is waiting for one. Five
of the nine panes stage nothing at all: Appearance and Notifications are kept the
moment they are clicked, Account acts at once, and Shortcuts and About are only
there to be read. A Save pinned there regardless spent most of its life under a
pane it could not affect, saying "not saved yet" over settings that were already
on disk. So it is drawn while the panel differs from what is stored, and the
whole panel is what is compared: an endpoint typed on Provider keeps the Save
reachable from Shortcuts, which is what stops the rule from turning "there is
nothing to save here" into a way to lose an edit.

A key is the one field that cannot take part in that comparison, because a stored
one is never read back. So a key box counts as an edit whenever it holds
anything, spaces excepted, which is the same rule that keeps it out of the patch.

A save clears every staged key and duration. A blank value means "keep what is
stored." Provider, E2B and Kernel keys also close their editors. Each shows
"API key saved," the redacted hint returned by the runtime, and a Change key
button. Storage is the fact this status reports; saving does not test the
connection. The Provider pane keeps Test connection available for that. Cancel discards a replacement without clearing the stored
key, and a failed save leaves the editor and its draft intact. All three editors
keep their state across section changes, just like the values in them. Changing
an inference endpoint opens the key editor, because another service usually
needs another key. Leaving it blank still keeps the saved key, as the hint says.

The three durations stay editable and return to placeholders read from the save's
answer, because the runtime clamps them: a box still reading 2000 under "Saved."
would claim a machine sleeps after thirty-three hours when what was stored was
twenty-four. The limits likewise display what the runtime returned.

Native file pickers share the app's button border, surface and hover treatment.
File pickers, checkboxes, radio buttons, selects and disclosure summaries also
carry a pointer cursor, including the labels that toggle a checkbox or radio.

Two things open onto a named section rather than onto the top. The banner that
says there is no API key opens Provider, because landing on General with the key
two sections away was a step nobody wanted, and the shortcuts key opens
Shortcuts. The palette's own row opens the surface rather than a section: it
lists what is in there, so the row is found by searching for "notifications" or
"appearance", and the nav is the first thing under the cursor once it is open.

**A pane is named once, and it is not the id.** `workspace` is what a page sends
and Host is what the pane is drawn with, so `src/lib/sections.ts` holds the id,
the label and the nav together, and the two sentences that name a place name it
from there: the tooltip under a quick action's button, and the sentence an agent
reads about the screen (`domain/view.rs`, whose table `manual.test.ts` holds to
the labels). An agent that said the id would describe a pane whose name is on no
screen, which is exactly what renaming one is for.

The provider list is presets, not a registry. Guaca speaks one protocol and the
field is a text box, so the failure it exists to prevent is an endpoint that is
off by a path segment and fails on every turn of every agent with an error from
somebody else's server. A local endpoint is marked as local because that changes
what the key field means: an empty key beside a warning about a missing key is a
state an operator will try to fix forever.

So an empty key is not refused before the endpoint is asked. The runtime sends
no Authorization header, and the endpoint decides: a local server answers, and
one that wants a key refuses, which is reported as that endpoint asking for a
key rather than as a missing OpenRouter key. The banner asking for a key is
shown only for a preset that needs one, and a custom endpoint suggests no
preset's model.

About says the version this build ships as, and the commit behind it. It said
only the commit for as long as `package.json` and `tauri.conf.json` were
placeholders that never moved, and that stopped being true when releases started
bumping the three version files together: a bare hash is not a number anybody
can quote, and `Version 0.2.0 (99f80ed)` is both halves — the release it came
from and which build of that release it is. `0.2.0` alone is the lie in the
other direction, because `main` and a release can read the same version and be a
week apart.

`vite.config.ts` substitutes both while the bundle is built, and
`src/lib/build.ts` is the one place they are read back from. Nothing is asked at
runtime, because the built app carries no repository to ask. A tree with
uncommitted edits to tracked files on top of that commit gets `-dirty`, because
an unqualified hash sends whoever reads it to check out a commit that did not
produce the build in front of them. An untracked file does not count: nothing is
built from it unless a tracked file names it, and when it counted, a note left
in the checkout made a desktop built from `main` read as a different build from
the same commit running on a box. A build made outside a repository at all draws
the version with no commit after it, and one with neither draws a dash: it is
still a thing to say rather than a failure worth a banner.

The rest of the pane is the same question. About used to say the agents run in
this app and "not on anybody's server", which was true of the single-process
desktop and is false of this one: `guacad` runs them, in a container on the
operator's own machine or on a box they connect to, and the window is a client
of it. So the pane names the host, says the work continues while the window is
closed as long as that host is awake, and says what the host keeps — including
that this app holds only the host's address, its token and the operator's
display preferences.

## An agent can read the settings, and what the operator is looking at

`settings` with `read` hands an agent the settings every agent runs on, its
group's overrides, the host's version and one sentence about the screen: which
channel is open and which pane of Settings or a group's settings. No key and no
fragment of one is in it, and an endpoint is shown without any credentials in
its address. Changing a value goes through the operator; *A settings change is
a permission with its own diff* in `docs/ATTENTION.md` is that half.

The sentence about the screen comes from `report_view`, which the page sends
from `useReportView` whenever what it shows settles, and only while its window
has focus. Several windows can show one host, and the one the operator touched
last is the one they mean by "this". The host keeps it in memory: it describes a
moment, and a restart ends that moment. A pane name reaches a prompt, so the
host keeps only a single lowercase word and drops anything else rather than
quoting it. A host too old for the command says so once and the page stops
asking.

This is the pull half of what Hermes does with its desktop tools. Nothing is
pushed into every prompt: the screen changes far more often than a turn starts,
and a line that changed on every click would cost the prompt cache on every
turn for a fact most turns do not need.

## The sidebar's foot holds pages the groups keep, and a click on one is the foot's

The sidebar's foot (`StatusBar.tsx`, which was a bar under the reading column
until the frame lost that row) names the host this window shows, marks it when
its build and this window's are not one build, holds the pages pinned to it,
and the operator's quick actions. Both are settings on the host, so every
window draws the same foot and a change reaches them through
`settingsChanged`. The places head it: *The places are at the foot of the
sidebar, and at the foot of the sheet*.

**The host's name is the status, and its version is a click away.** The item
read `Host 0.2.0`, which is the least useful half of what it knows: a version
is what an operator quotes in a bug report and never what they act on, and the
item is a button into Host settings, where it can be acted on. `lib/host.ts`
names the place instead — `This Mac` for the window's own workspace and for a
host on this Mac, `Remote host` for a box, `This host` for a browser, which
cannot tell a box from a container — and adds the drift in words beside it:
`· other build` for one version on two commits, `· app older` and `· host older`
for the two directions a release can differ, and nothing when the two agree.
The `data-drift` color is still drawn, because a skew is the one fact on that
row that breaks commands; the words are there because a color alone is a
difference only somebody who already knows the rule can read. A window that is
a browser compares nothing: its page is the host's own bundle, so a stale one is
`pageStale`'s sentence above the conversation rather than a skew on the bar.

**A widget is a kept page, not a new kind of thing.** The bar was data from a
closed set because the only alternative was Hermes's: an agent's JavaScript
running in the window with the app's whole authority, which its own loader
says is not a capability boundary. The artifact origin is one. A page there
reaches no network and cannot read the document that framed it, so a widget can
be code without the bar trusting it. What an agent puts on the bar is a page its
group already keeps: owner, versions, reads and history are the artifact's, and
the pin (`domain/widget.rs`) is only where it sits, how wide, and how often its
reads run.

**It is drawn from a second document.** A version can carry `condensed`, at
most 16 KB, beside the page. Separate rather than one page that folds itself
down, because a pinned widget runs all day and a page can be half a megabyte of
chart library, and because the cap is what keeps it condensed: a page that
shrinks itself can still put a small copy of everything in the strip. The two
share a version, so the number on the bar and the board behind it are one
version of one thing, and a restore puts both back.

**The bar sets the box.** One row high, narrow or wide, chosen with the pin. A
frame on another origin cannot be measured from outside, and a page that
reported its own width would be a page deciding how much of the bar it takes.
The frame is handed the bar's colors as `--guaca-*` and defaults for one line
of the bar's text, solved from the operator's theme in `lib/widget.ts` and set
at zero specificity, so the page's own rules win. A system face, because the
app's face is a bundled web font and the frame loads fonts only as `data:`. The
`artifact` tool tells agents the two widths in pixels, and `widget.test.ts`
holds that sentence to the stylesheet.

**A click is the bar's.** The frame takes no pointer events and a button of the
bar's own lies over it, and a click opens the page in Artifacts, where its
reads are allowed, its history is kept and its own buttons reach its owner. A
popover above the bar was the first design; the dialog already is the main
view, with everything a page needs around it. A frame on another origin
swallows its clicks, so the button is also the only way the bar could open
anything, and a strip of small controls that each spend a turn of the owner's
is a strip of mis-clicks.

**An agent's pin is the operator's yes, once, for the placement and the
reads.** `artifact` with `pin` parks the turn on the desk as a settings change,
because the bar is a setting and the one surface every group shares. The card
names the page, its width, every read it makes, how often and as whom, and a
yes allows those reads if the page's current version still declares exactly
the list the card showed: another agent can edit the page while the card waits.
Everything that would make a yes useless is refused before anybody is asked: a
page with no condensed view, one already there, a full bar, another group's id.
The operator's own pin, from the page in Artifacts, asks nobody and allows
nothing; the reads are allowed above the page, where the list is drawn.

**The row in a page's foot is drawn for every page, including the ones that
cannot use it.** It used to render only for a page whose owner had already
written a condensed view, so the feature was invisible to exactly the pages
whose owners needed to learn it exists. Every page now shows the row; one with
no condensed view shows both widths refused and says why beside them — no
condensed view yet, and who can add one, named as the page's owner where it has
one and as any agent in its group where it has none — described by the field
that refuses them rather than left as an unconnected sentence. A page pinned while
the version on screen has no condensed view, which a restore can bring back,
says that instead and can still be taken off. A host older than the bar's pages
sends no `widgets` at all, and that host draws no row, because a control it
cannot honour is worse than no control.

**Reads run on the pin's clock, and only where they are seen.** Minutes between
reads are chosen with the pin, from one to a day. Each is a connector call as
the page's owner, with no model. A hidden window stops them, and coming back
reads again if the last one is older than the clock. Reads nobody allowed are
asked for once, so the page can say they are waiting, and not again.

**Deleting a page takes its pin with it.** Deleting one and disbanding its group
both end in `Runtime::unpin_missing`, so no slot is held by a page that is
gone. Every agent's prompt marks its group's pages that are on the bar, because
an owner that does not know changes the board and leaves the strip saying last
week's number.

**Quick actions are the operator's own.** A quick action is data from a closed
set (`domain/quick.rs`): send one agent a fixed message, or open a channel, the
calendar, For You, a Settings pane or a group's settings. A message a button
sends arrives as `[OPERATOR]`, on a click made without reading the text again,
which is why agents used to ask for them through a card that quoted the whole
message. They no longer can: what an agent wants on the bar is a page, and a
page's click opens the page rather than speaking for anybody. A button an agent
asked for before that is still drawn and still says who asked.

## A window whose host has gone is not live, and says so

The window is a client and its host is somewhere else, so the worst thing it can
do is go on looking like it knows what is happening: the rail still says who is
working, the transcript still ends where it ended, and nothing on the page says
that is a picture of a minute ago. The banner has always said so, but only after
a call failed, which makes the way an operator learns their host is gone is by
asking it for something (`AUDIT-2`, finding 3).

**The socket closing is the fact, and the store is where it lands.** A call that
fails says the host did not answer; the event socket says nothing is arriving,
which is the same fact earlier and without anybody asking. `transport.ts` hands
the close up as the same `unreachable` refusal a call uses, so it is
`Store::linkDown` that turns it into the banner a failed call would have raised —
the address, `Retry`, and the way to Host settings — and `linkUp` that takes
it back when a redial answers. The sidebar's foot names the host, so it is where a
person reads *since when*: `Remote host · last heard 14:32`, in the quiet ink a
note is set in. The page is also drawn as an earlier one: `data-link="down"` on
the window reduces the transcript's ink and leaves its place, because a column
that emptied or turned a warning color would be a page that had lost the
conversation as well. The composer is untouched — what the operator writes is
still theirs, and the host takes it when it answers.

**A close is not news until the redial has had its chance.** The first redial
waits at most `RETRY_FLOOR`, and a host that is answering takes the connection in
milliseconds, so a socket that comes back inside `LOST_GRACE` was never gone.
That covers the two closes that are not the host leaving: this page drops a
lagging socket itself, and a host closes one that fell behind. The mark is raised
once per silence, not on every failed attempt, and the page that stops watching
never raises it at all: a reload, a token screen and a second window's close all
end in this teardown, and the mark would outlive the page that knew it.

**An update restarting the host is not a host that left.** `docs/UPDATES.md` is
explicit that not answering during an update is drawn as the host restarting,
and the panel that started it says so for as long as it takes. `lib/link.ts`
holds that rule where the rest of the window can read it, and `HostMonitor`
extends it on every read that says an update is underway, so the banner never
argues with the panel. It is a length of time rather than a flag because the read
that would clear a flag is the one thing a quiet host cannot provide: long enough
for a container to stop, copy its volume and pass a health check, and short
enough that a host still gone afterwards is worth saying. The host answering ends
it early.

## The workspace follows the selected surface

Every preset draws the same window: the sidebar with its head and foot, and
the conversation under its one-row header, with a raised composer. The light and dark
surfaces are solved independently, and Match system follows the operating
system as its appearance changes. `data-surface` is always `light` or `dark`;
the system preference is resolved before it reaches the document.

The machine viewer keeps its own dark surroundings so its chrome does not
compete with the screen it shows. Interface scale changes the root font size;
the Groups sheet's two columns are capped against the viewport (`--rail-w` and
`--grail-w`) so they cannot cover a small window. Both scale and surface are operator
preferences in `localStorage`, not runtime settings.

## A theme is four choices, and every color in it is solved

Appearance offers Studio, Signal, Field, Violet and Paper presets. The default
is Studio: obsidian grays with amber attention, the interface reading face and
seasonal looks off. Violet is the neutral look that was the default before it,
and Signal the blue-gray look before that. A blob whose mark is older than
`LOOK` in `lib/prefs.ts` is moved once on load: grays and temperature still
holding the default of the build that wrote it go to Studio's, and the seasonal
switch goes off, since it was on only because it was the default. Every save
writes the mark, so a Violet or Signal chosen afterward stays. A preset chooses the palette and
reading face; it does not change the layout. Each has a light and a dark surface, and Match system is the default.
The choice stays in local preferences and never reaches the runtime.
Studio draws fixed grounds from the approved mocks instead of a lightness
ladder: in dark a #131417 page on a #0e0f12 rail with #272a32 hairlines, in
light a white page on a cool gray rail, so the page is `--ground` rather than
`--sunken` (`--page` is solved with the rest), and temperature does not move
it. Signal uses cool blue-gray grounds, Field uses mineral greens, Violet uses
neutral grounds, and Paper retains the warmer paper palette. Each gives the
system's own words a hue of its own: blue, teal, violet or slate. The action
color is ink under every preset: a primary or send control is filled in the
text color with the ground written on it, so the one thing to press reads as
the darkest thing on paper and the brightest in a dark room. The send control
is filled in the action color even before a draft is entered, so its position
is visible while it is disabled.

A dark surface has four layers, each a step lighter than the one under it:
sunken (the page behind the columns), ground, raised (a card or a field) and
popover (a menu, the palette, a dialog), and the rail has the same ladder. Each step is at least 1.08 to 1 and raised clears sunken by 1.2 to 1,
whatever the grays, temperature or contrast, which `theme.test.ts` measures. On
paper a popover is drawn as raised and its lift's shadow carries it.

A palette is expressed through the four theme choices: gray hue, attention hue,
contrast and temperature. `lib/theme.ts` solves the semantic colors against
contrast ratios, including text, control edges and focus. `theme.test.ts` checks
both surfaces and the combinations the controls can reach. The stylesheet's
initial token blocks are also checked so first paint is not an unmeasured palette.

A structural rule and a control boundary have different jobs: `--rule` divides
content, while `--edge-control` must meet the 3 to 1 contrast required for a
visible control boundary against its adjacent surfaces.

The attention color is two colors now. `--attention` is an ink, legible as
words. `--attention-fill` is a shape, a badge or a dot or the mark on a parked
face, bright enough to be recognized and carrying its own text color in
`--on-attention-fill`. One value cannot do both: an amber dark enough to be
read as text on white is brown. Fills are separated from the danger fill by
lightness, which is the axis red-green colorblindness keeps.

And it is spent only on attention. It had become the focus ring, the primary
button, the send button, every toggle that was on, every link, a running job
and the streaming caret, so "you tabbed here" and "answer me" were one ring.
Focus rings and drop targets use a neutral token independent of the theme's
system color. Something running is drawn in ink, and the system's chips and
banners sit on a neutral wash. Primary and send buttons use the action fill
and its paired text color. `styles.test.ts` fails a focus rule or an on-state
spelled from the attention color, a fill or an edge in the system color outside
a focus rule or a drop target, and a fill whose text is not its own on-color.
The groups' waiting count is amber like every other mark that means needs you,
and so is the menu bar's attention glyph: one color for a waiting question on
every surface, and red only for something that failed. `styles.test.ts` fails a
waiting count drawn in anything but the attention tokens.

The theme reaches the document as a second pair of token blocks, `:root` and
`:root[data-surface="dark"]`, in one `<style>` after the stylesheet. Not as
properties on the root: those would pin the columns to whichever surface was
current when they were written, and the surface would stop switching in CSS.

Two days a year the window is decorated: Thanksgiving, the fourth Thursday of
November by the US rule wherever the operator is, and December 25. Each is one
local calendar day on the viewing device, read by `seasonOn` in
`lib/season.ts`, which is checked again at the next local midnight and whenever
the window is focused or shown, because a sleeping laptop skips its timers. The
date is recomputed every time rather than counted down, so a clock change or
DST cannot strand a season. On the default look the season moves the grays
and the system's voice through the same solver, with amber and red held to
their everyday values; on a look the operator chose, their palette stays and
only the decorations come. The decorations are illustration only: an accent on
every face anchored to its own outline, a greeting under the date, a garland
along the conversation's header rule, a scene in the roster's spare room, and
a slow pattern in the gutters masked off the reading column. None of their
colors is spent on text, a chip or a control, and none of it moves under
reduced motion. Appearance's Seasonal looks switch turns all of it off.

## Type is one interface face, one reading face, six roles and a reading size

Inter carries the interface, loaded with its optical-size axis so a title comes
from the display cut and a line of text from the text cut. Every piece of text
is one of six roles: meta 12/400, support 13/400, UI 15/400 and 15/600, reading
16/400 and title 20/600. Two weights and five sizes are what a screen can tell
apart at a glance; the nine-step ladder with four weights let one screen reach
24 styles, and nothing ranked above anything else. That is the job a
second family, Instrument Sans, used to do, so it is gone. An operator can pick
the system's own face instead, which is SF Pro on a Mac, or Atkinson
Hyperlegible, whose letters are drawn so no two are easy to mistake. Each brings
its own monospace.

What agents wrote is `--font-read` and `--type-read`. Signal uses the
interface face for reading; Field and Paper use Literata. A preset selects its
reading face alongside its colors, while interface typeface and reading size
remain separately adjustable.

Only the transcript and the composer spend `--type-read`, 16px until an
operator picks another size. A reading size that moved the rail and the controls
would be the interface scale under a second name, and somebody who wants long
replies at 18px has not asked for an 18px rail.

Labels are sentence case in the interface face at 12px. They were 9px uppercase
monospace, and later 11px tracked capitals. Nothing is set in capitals now, not
even the running head over a turn, and nothing in italics: your own words were
italic gray, which read as less than the agent's. Mono is for code a person
reads as code, a `<code>` element, a diff, a file or a webhook line; times,
counts, model names and keyboard keys are set in the interface face.

Every face ships with the app and none is fetched until something is drawn in
it. Literata is most of the weight, at 729 KB across its subsets and italic,
and an operator who never picks it never loads a byte of it.

## An interruption has to earn it

Guaca keeps working while nobody is looking, which is the only time a
notification is worth anything: routines fire on a schedule, a parked turn waits
ten minutes for an answer, a cascade settles long after the message that started
it. All of that matters when you are elsewhere and none of it is worth a badge
while you watch it happen.

So the host decides, once, for every window, and it starts quiet: what needs
the operator and what failed interrupts them, and finished work interrupts only
someone who is away. The decision used to be each window's own, which meant a
window that was closed decided nothing, a reminder due at that moment was spent
on nobody, and two open windows raised every banner twice. Now the host keeps an
outbox, and docs/ATTENTION.md has the table it decides from.

- **Something that needs the operator**, a parked permission request, a
  question, an agent that cannot go on, or decisions due for review, reaches
  them as it happens, unless the window with focus already shows that agent's
  conversation. A notification still brings the question to the operator.
- **A run that failed**, or that a restart cut off, is the same: it interrupts
  unless its channel is the one on screen.
- **A run that finished** interrupts only an operator who is away, and not one
  banner each: everything that finishes in ten minutes is one item, "3
  finished", with a line from each closing note. Finished while they were here
  and still unseen when they leave, it joins that item. Finished while they stay,
  it waits in For you.
- **A routine starting** is not news. The banner that used to say a routine had
  fired said what it was asked to do, before anything had been done; what it
  finished with is the line that reaches the operator now.
- **A run the operator stopped**, or a check that found nothing, reaches nobody.

Away is two minutes without a window with focus. Each window says when it gains
focus, again while it keeps it, and when it loses it, and the host keeps the
last of these per window in memory. What an agent reads about the screen is
still the last view a focused window reported: whether anybody is there is the
host's business, not the model's.

One window shows each banner. The host offers it to all of them, and the first
to claim it is the only one that draws it; a window that connects later asks for
what nobody claimed, so a reminder due while every window was closed is shown
when one opens. Answering, clearing or reading the thing a banner was about
withdraws the banner. Three switches in the host's settings, the same for every
window, turn off what needs the operator, failures, or finished work.

A window claims only what it can show: one the operating system or the browser
will not let notify leaves the offer to another window. More than three waiting
when a window connects are one banner, "While you were away", that opens For
you. A click on a banner brings the window forward and opens what it is about.
Offers nobody claims expire after a day.

There is a button that sends a test notification, which is the only way to tell a
refused operating-system permission from a working one, except on a Mac.

macOS keeps a switch per app and will say where it stands, so there the app
reads it (`notifications.rs`) instead of trusting the notification plugin, which
answers "granted" on every desktop without asking anyone. Banners go through
`UNUserNotificationCenter`, by turning on notify-rust's `preview-macos-un`
under the plugin: the older `NSUserNotificationCenter` it used by default never
asks for permission, shows nothing while Guaca is in front, and reported every
banner as raised, so a Mac with Guaca switched off took every delivery and
showed none. Now a Mac that has never been asked is asked when the first offer
arrives, before the window claims it, or when the test is pressed. Offers that
arrive while the question is up wait on the same one. Only a yes claims; a Mac
that says no claims nothing, so the offer stays with the Host for another window
or the push, and the test says so. The
Notifications pane states which of these it is above the test button, with a
way to System Settings when the answer is no.

On a Mac the app hands each banner to macOS itself (`notifications.rs`), not
through the plugin. The plugin's hand-off refused whenever the app's main thread
was busy at that instant and dropped the banner without a word, so a delivery
the window had already claimed could vanish, and a click on a banner that did
appear could do nothing. Now the window hears whether macOS took the banner,
and a click comes back as an event. A test macOS allows and still refuses to
take says "Not sent. macOS did not accept the notification." A delivery claimed
and then refused stays in For you and in its channel, but no other window and
no push is offered it, since the Host counts it as shown. A copy run straight
from the checkout is not an app bundle, which `UNUserNotificationCenter` needs,
so it raises nothing and the pane says why.

## The menu bar is Guaca with the window shut

A notification is a thing that happened. The menu bar is the state of things,
standing, for as long as the window is not what you are looking at. Those are
different questions and neither answers the other: a banner about a parked turn
is gone in four seconds, and the turn is still parked.

So there is a presence in the menu bar: an icon, and the panel it opens.
`menubar.rs` decides what the icon says and where the panel stands, `tray.rs`
draws both, and `components/MenubarPanel.tsx` is what the panel shows, which is
what makes every judgment below arguable in a test rather than by squinting at
a corner of the screen.

- **The glyph** is state without being looked at. An outline when nothing is
  running, filled when something is, and warm red when something is waiting on
  you. That last one is the only glyph that is not a template image, and giving
  up the menu bar's own light-and-dark tinting is the price of it: macOS tints a
  template image to match the bar, so a template glyph cannot have a color.
  Worth paying exactly once, for the one state that must not be missed.
- **The title** is the count of things waiting on you, and nothing else. Menu
  bar width is shared with every other app on the machine. A number that is
  always there becomes furniture and stops being read; one that appears only
  when something is waiting is information. The spend is deliberately not here.
- **The tooltip** is one line on hover: what is happening, how many finished
  runs are unseen in For you, and what the session has cost. The glance that
  costs no click and no width. Finished work is said here and only here on the
  icon: "1 needs you, 4 finished in For you" beside something waiting, and
  "nothing running, 4 finished in For you" without. The glyph and the title stay
  what is waiting on you, because a finished run is not.
- **The panel** is a left click. What is waiting, answerable where it is seen;
  who is doing what; and a line to any one of them without bringing the window
  back. The right click is a two-item menu, Open Guaca and Quit, for the times
  the panel is not what is wanted.

**The panel replaced a menu, and the reason is one sentence the menu's own code
wrote.** A question from an agent was counted in the menu and could not be
answered there, because its answer is a word and a menu item is a thing you
click. The same is true of a line to an agent and of a reply to read: a native
menu can list who is working and take a verdict on a permission, and nothing
past that. A panel is a page, so it can hold the desk's own cards, the rail's
own rows and a field to type in. This document used to say a popover was a
whole webview to position, blur and keep in step for the sake of drawing a
sparkline nobody asked for. That was right about the sparkline. It was wrong
about what a person wants from the corner of the screen, which turned out to be
answering and replying, and neither fits in a menu.

**The panel is a second client of the host, not a view the window feeds.** It is
this frontend again, on `menubar.html`, with a store of its own and its own
socket to whichever host the window is attached to. The tray tells it which
host that is, because the window reports it, and makes the panel only once it
has: until then the icon opens the window, which is where the host is chosen.
A different host is a reload, like the window's own. Two stores reading one
host agree because both read the host, and an answer given in one reaches the
other the same way any change does. What must not happen twice is what the
window does for the whole app: notifications and the icon's report stay the
window's alone, and the panel does neither.

**Where a person is told it exists.** Settings → General and the last step of
onboarding each carry one line saying what the panel is for: what is waiting on
you, who is doing what, and a reply without bringing the window back. Neither
says it in a browser, and the gate is `desktop` rather than a capability. What a
deployment can do is a fact about the runtime (`domain/deployment.rs`), and a
menu bar is a fact about the window: the desktop app showing a box still has
one, and a browser showing anything does not.

**What it shows is the window's, smaller.** The desk from For you, card for card,
with "Open conversation" bringing the window back at that conversation. Under it, For
you's Did not finish lines, each with Try again, then its Finished lines, five of
each and then one line that says how many more and opens For you; a line brings the window back at its agent's channel and marks the
run seen. The rail's rows,
ordered for the question the panel is opened to answer: whoever is working,
then whoever spoke last, then the paused. A group named on a row only when there
is another group to tell it from, which is the rule the groups' column is drawn
by. A conversation is the last three things the operator and that agent said to
each other, the reply being written if there is one, and a field; peer traffic,
tool calls and routines are the window's, one click away, and a reply taller
than the panel can spare is cut with a way to the rest of it. The spend is the
session's, under the same floor the meters use.

**The panel is exactly as tall as what it shows.** The page measures itself and
the tray sizes the window to it, up to a ceiling past which it is not a glance
any more, and never past the room under the menu bar. It stands centered under
the icon, pulled in from a screen's edge rather than hanging off it. Which
screen is less simple than it looks: the icon's position arrives in pixels at
the scale of whichever display its menu bar is on, and a Retina laptop beside an
older monitor can read those pixels as being on either. `menubar::place` asks
each display and keeps the one that reads the icon at a menu bar's height.

**Opening the panel brings Guaca forward.** A menu bar panel on macOS is
usually an `NSPanel`, which can take the keyboard without making its app the
front one, and Tauri makes no such window. Turning this one into one means
changing its class under the windowing library, which objc2 documents as
undefined unless the new class descends from the old, and it does not. So the
panel is an ordinary window: clicking the icon activates Guaca, as clicking any
of its windows would; clicking elsewhere hides it; and closing it with the icon
or Escape while the window is not open hides the app, which is what hands the
keyboard back to whatever had it. What that costs is the one place a panel
could not go: over another app's full-screen space.

**Closing the window puts Guaca in the menu bar instead of ending it.** Tauri
exits when the last window closes, and for this app that is the wrong default:
the menu bar icon is where the operator sees that something is waiting on them,
and a close that quit would take it away the first time somebody tidies their
screen. A hidden window is not a closed one, so preventing the close is the
whole mechanism. Command-Q and the menu's own Quit still quit, except while the
app is updating its local host, which holds the quit until the update is done.

Quitting stops no agent and no routine, because the app runs neither: it is a
client of the workspace's host. A local host is a Docker container on this Mac,
so its routines keep firing after the app quits for as long as Docker is running
and the Mac is awake, and they wait while Docker is quit or the Mac sleeps. A remote host
keeps firing whatever this Mac does.

That is conditional on the icon having built, and the condition is the point
rather than caution: an app with no window and no menu bar icon is one the
operator cannot see, cannot reach and cannot stop. If the tray did not build,
closing the window quits exactly as it used to.

**"Stop" is the counterpart to that change.** A window that is gone is not a
workspace that has stopped, and the cost of finding that out late is money. It
sits beside the spend in the panel, appears only when there is something to
stop, and is a run-level stop like the one in the working line: what the
operator wants to end reached however many agents it reached.

**The icon is read, not accumulated.** The tray process holds no workspace, so
the icon is drawn from a presence the window reports: the roster, the activity
map, what is waiting and what the session spent, as the window's store holds
them. Each report replaces the last rather than adding to it, so a missed one
is corrected by the next instead of carried forward. It is also the whole of
what the icon knows, so a report the tray refuses is an icon that never
changes: one field Rust required and the window had stopped sending did exactly
that, and the icon sat at "nothing running" whatever the group was doing. The
two lists are compared by `ipc.contract.test.ts` now, and a refusal is logged
to the window's console rather than swallowed.

## Every key the app answers to is in one list

The app answered to a dozen keys and said so nowhere, which is the same as not
having them. The Shortcuts pane is that list.

It is a reference rather than a rebinding system, deliberately. Nine of these
keys are handled by the component that owns the surface they act on — Escape by
whatever is open, Enter and the arrows by the composer and the palette — so
rebinding would mean routing all nine through one dispatcher, and a setting that
appears to rebind a key while only moving one of them is worse than no setting.
The fixed ones are listed as fixed, and the ones listed under *Anywhere* are
matched from the same table the pane draws, so a key listed there is a key that
works: Command K opens the command menu, Command 1 to 9 open the agents the menu
numbers, Control Tab and Control Shift Tab step in that same order,
Command F searches messages and files, Command comma opens settings, Command slash
opens the list itself, and Command Z takes back an answer while it still offers
Undo. The keys of the command menu and of Needs you are listed under those two
surfaces, from the same table, and `keybinds.test.ts` holds that each is there.
The agent navigation keys act from the top command menu, but do nothing with
a dialog over it.

`mod` means Command or Control on every platform, both accepted. Only the label
follows the platform: a label naming a key the keyboard does not have is worse
than none.

## Stop is a control on the conversation, not on the agent

It sits in the working line, always visible rather than on hover, because a
control that appears on hover is a control nobody knows is there and this is the
one thing on screen that costs money to leave alone.

What it stops is the run. A message that reached four agents is one conversation,
and stopping only the one on screen would leave the other three working on the
operator's bill. The button knows which run to name because the runtime already
said so: a placeholder opening in an agent's channel is the runtime's own
statement that this agent is working on that run, and the entry is dropped when
the run settles. Not read from what `sendMessage` returned, which only knows
about conversations the operator started — a routine's work and a peer's request
are exactly as worth stopping.

## The roster fits beside a narrow conversation

At phone widths the roster sits above the conversation and scrolls sideways
so the composer keeps its width. Names and statuses wrap, and every agent can be
swiped fully into view. Shortcuts are drawn only where there is a keyboard,
and there only while the modifier is held. A touch screen, the same
`(hover: none) and (pointer: coarse)` the touch block keys on, draws no key hint
anywhere: not in the strip, the Groups sheet or the command menu, while a narrow
window with a mouse still does. Opening an agent brings its row into view
without moving the conversation.
When the keyboard leaves little height, a picker shows the same names,
statuses, and keys without pushing the composer offscreen. The shortest
viewports hide the footer and composer hints while the keyboard is up.

The foot of the strip keeps the width of what is in it and scrolls sideways
rather than shrink, because a row that shrinks below its children draws one
item into whatever follows. In the agent's header the
name keeps its width up to `--pane-name-share` of the header, and the tab list
is what scrolls, so a name of ordinary length is never cut to a letter.
`scripts/verify.py phone` holds all of it at 360, 390 and 430 wide.

Groups are chosen by name on a phone: the Groups sheet draws a labeled select
above the list, and a touch scrolling the agent list never starts a reorder.
Settings uses a labeled section picker above its pane, and Search has a visible
Cancel button; dialogs fit the viewport, controls have touch-sized targets and
inputs stay large enough to avoid Safari's focus zoom. The visual viewport
sizes the workspace while the keyboard is up and follows Safari's pan. Pinch
zoom does not resize that layout.

`scripts/hosting-browser.mjs` checks touch hit targets, phone widths, draft
preservation, constrained viewport height, dialogs and the wide layout against
a scratch daemon. On a phone it finds an agent by name through the Groups
sheet's Command menu, the one place that finds agents now that Search finds
messages and files. Set `GUACA_BROWSER_SHOTS` to retain screenshots for visual
review. The viewport event suite covers keyboard resize, pan and zoom without
depending on a particular device keyboard.
