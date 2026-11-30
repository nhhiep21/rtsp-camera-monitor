# AI retrospective

_TODO (candidate): this draft was written by the AI assistant from [AI_LOG.md](AI_LOG.md).
Rewrite it in your own words and keep only what you agree with._

**How I used it.** Claude Code with Claude Opus 5.5 ran in my editor, with access to my terminal,
for the whole project. After we agreed on a plan, it wrote almost all of the code: about 2,000
lines of backend Python, 760 lines of browser code, 1,100 lines of tests and 800 lines of
scripts. It also ran and measured that code and drafted the documents. AI_LOG.md records six
sessions and what was checked in each.

**What worked.** The best results came from measuring before deciding. Before any code was
written, ffprobe found the 10.4 s keyframe interval of fall2.mp4, which set the 15 s first-image
timeout. FFmpeg's real error messages, captured before the parser was written, became its test
cases. The reconnect backoff limits came from three fault-injection runs, not from a guess.
Speed was the other gain: the system ran end to end early, which left time to measure instead
of rushing.

**Where it was wrong.** It was wrong in the same confident tone as when it was right:

- It claimed that one decoder thread halves the CPU cost. The number came from a file
  throughput test and did not hold on a live stream (61 % vs 65 % of a core).
- It assumed error messages that FFmpeg does not print, and it did not know that MediaMTX 1.21
  starts a MoQ server by default.
- Its first pacing loop added 21–83 ms of latency per viewer.
- Its first benchmark counted 16 forgotten background streams as API CPU (118–134 % for 4
  viewers).
- It was about to put a browser CPU figure into this report that was only a guess.
- Its 12-hour soak script would have stopped changing settings after 5 hours.

None came with a warning. Each was caught by a measurement that did not fit another one, by a
test, or by looking at the output.

**What I verified and how.** Every number is treated as a claim. It must come from a command
whose output is in the log or in docs/results/, and it must agree with the other numbers. A
bug fix needs a regression test that fails on the old code. A flaky test was run eight times,
not once. The charts, the diagram, the UI and this report were rendered and looked at.

**What I would do differently.**

- Build the benchmark harness together with the ingest worker, not near the end: the
  contaminated measurement would have shown up sooner.
- Ask for smaller changes, each with a test. The AI writes code faster than I can review it,
  and I must be able to explain every line.
- Check the company's rules before a cloud AI sees its material: the AI viewed screenshots
  with frames of the sample videos.

**Overall.** The AI made this scope possible, but only with verification as a fixed step. The useful question was never "does the code look right?" but "what output proves
it?".
