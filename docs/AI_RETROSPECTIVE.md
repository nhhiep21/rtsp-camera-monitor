# AI retrospective

**How I used it.** I used Claude Code with the Claude Opus 5.5 model in my editor, with access
to my terminal. I chose the task (B1) and the stack (Python, Docker, PostgreSQL). We agreed on a
plan, and I approved each step. The AI wrote almost all of the code (about 4,800 lines with
tests and scripts), ran the tests and the measurements, and wrote the first drafts of the
documents. AI_LOG.md lists the main sessions and their checks.

**What worked.** Measuring first worked best. Before the code was written, we found that one
sample video has a keyframe only every 10.4 s, so the first-image timeout became 15 s. Real
FFmpeg error messages became test cases. The reconnect delays came from fault-injection runs,
not from a guess. The AI was also fast, so there was time to measure and fix.

**Where it was wrong.** It was often wrong, and it sounded just as sure as when it was right:

- It said one decoder thread halves the CPU cost. On a live stream it was 61 % against 65 %.
- It guessed FFmpeg error messages that FFmpeg does not print.
- Its first pacing code added 21–83 ms of latency.
- Its first benchmark counted 16 forgotten background streams as API CPU.
- The report draft said OpenCV has no read timeout. OpenCV's own source shows one.
- Test steps for every camera state found two bugs in the code that applied new settings.

Each was found by a measurement that did not match another, by a test, or by checking a
source.

**What was checked, and what I did myself.** Every number in the report comes from a command
whose output is kept in docs/results/ or the log. Each bug fix has a test that fails on
the old code. The AI ran most checks in my terminal. I changed camera settings in the web UI
while the cameras were streaming and saw the changes apply. I asked for a check of every
deliverable against the assignment; it found the false OpenCV claim. At the end I chose to make
the core simpler: new settings now restart the camera's ffmpeg, and incidents are events with
alerts in the web UI. The removed parts served only the bonus points; now I can explain
every part.

**What I would do differently.**

- Ask for smaller changes, each with a test. The AI writes code faster than I can review it.
- Keep the design simple from the start.
- Build the benchmark tools early, and run a 12-hour soak test.
- Check the company's rules before a cloud AI sees its material: the AI saw screenshots with
  frames of the sample videos.

**Overall.** The AI made this scope possible in three days, but only because every claim was
checked. The useful question was not "does the code look right?" but "what output proves it?".
