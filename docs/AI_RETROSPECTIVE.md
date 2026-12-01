# AI retrospective

**How I used it.** Claude Code with Claude Opus 5.5 ran in my editor, with access to my terminal.
I chose the assignment and the stack, agreed on a plan with it and
approved each step. It wrote almost all of the code (about 2,000 lines of backend Python, 760 of
browser code, 1,100 of tests and 800 of scripts), ran and measured it, and drafted the
documents. AI_LOG.md records the main sessions and what was checked in each.

**What worked.** Measuring before deciding worked best. Before any code was
written, ffprobe found the 10.4 s keyframe interval of fall2.mp4, which set the 15 s first-image
timeout. FFmpeg's real error messages, captured before the parser was written, became its test
cases. The backoff limits came from three fault-injection runs, not from a guess.
Speed was the other gain: the system ran end to end early, which left time to measure.

**Where it was wrong.** It was wrong in the same confident tone as when it was right:

- It claimed one decoder thread halves the CPU cost; on a live stream it was 61 % against 65 %
  of a core.
- It assumed error messages FFmpeg does not print, and missed that MediaMTX 1.21 starts a MoQ
  server by default.
- Its first pacing loop added 21–83 ms of latency per viewer.
- Its first benchmark counted 16 forgotten background streams as API CPU.
- Its soak script would have stopped changing settings after 5 hours.
- The report draft said OpenCV has no read timeout; OpenCV's own source shows one since 4.6.

None came with a warning. Each was caught by a measurement that did not fit another one, by a
test, or by checking a claim against its source.

**What was verified, and what I checked myself.** Every number in the report comes from a
command whose output is kept in the log or in docs/results/ and agrees with the other numbers;
each bug fix has a regression test that fails on the old code. The AI ran most of these checks
in my terminal. I checked the running system in my own browser, changing a camera's frame rate
and output size from the Cameras dialog while it streamed; the event log shows each change
applied without interruption. Before submitting, I had every deliverable checked against the
assignment text. That check found the false OpenCV claim, which no test could have caught.

**What I would do differently.**

- Build the benchmark harness together with the ingest worker, not near the end.
- Ask for smaller changes, each with a test: the AI writes code faster than I can review it,
  and I must be able to explain every line.
- Run the 12-hour soak test to the end.
- Check the company's rules before a cloud AI sees its material: the AI viewed screenshots with
  frames of the sample videos.

**Overall.** The AI made this scope possible, but only with verification as a fixed step. The
useful question was never "does the code look right?" but "what output proves it?".
