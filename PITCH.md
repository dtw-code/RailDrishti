# RailDrishti — 3-minute pitch

Spoken portion: **457 words**, ≈ 3:00 at 150 words/min. Timings are cumulative.
Every number below is measured by this project's own scripts and is cited in
`PLAN.md`. Nothing here is estimated or borrowed.

---

## 0:00 — 0:30 · The problem

> Your entrance exam closes its gate at 8:30, in Delhi. You live in Lucknow.
> Twelve overnight trains, and every app on your phone tells you the same
> useless thing — the scheduled arrival time.
>
> Schedules are fiction in a North Indian winter. Your real question is not
> "when does this train arrive." It is **"will I make my gate, and if not, what
> do I take instead."** Nobody answers that one.

## 0:30 — 1:05 · How serious it is

> Here is what we measured on the Lucknow–Delhi corridor.
>
> Last December the **median** delay was **ninety-two minutes**. Not the worst
> case — the middle. On fifteen to twenty-three percent of winter night-hours
> visibility along the route falls below two hundred metres; near Kanpur we saw
> **sixty**.
>
> And being wrong doesn't cost an inconvenience. It costs the exam, the
> interview, the flight — a year of your life, decided by bad information.
> People cope by travelling a day early and sleeping on a platform. That is the
> state of the art.

## 1:05 — 1:55 · The solution

> RailDrishti works **backwards from your deadline**, not forwards from the
> timetable. You tell it: Lucknow to Delhi, 18 December, through the gate by
> 8:30, forty minutes for the last mile. It ranks every train on the corridor by
> one number — **the probability you miss it.**
>
> Lucknow Mail: **eighteen percent** — because it missed a sixty-minute buffer
> on twelve of its last forty runs.
>
> Then it keeps watching. Once the train is moving it reassesses from where the
> train actually is. Was eighteen percent, now seventy-one — because it left
> Kanpur eighty minutes down. It never silently swaps one number for another; it
> tells you what changed.
>
> And the probabilities are **calibrated**: when we say forty-five percent, the
> real rate was forty-one.

## 1:55 — 2:35 · The honest part — and the strongest part

> We built the machine-learning model. Then we tested it properly, on a
> time-based split over held-out December — and **it lost.** It beat a one-line
> baseline by **0.4 minutes**; live, it was nearly twice as bad as assuming the
> delay holds.
>
> So we **shipped the baseline.** RailDrishti is a statistical engine, not an ML
> product; the model stays in the repo as the ablation evidence. Fog and
> congestion are shown as context — they never move a number, because we could
> not validate that they should.

## 2:35 — 3:00 · AWS, and the close

> It runs serverless on AWS: Lambda behind a throttled HTTP API, DynamoDB with
> TTL, Amplify for the front end — under ten dollars of credits, concurrency
> capped on every resource, because a demo that bankrupts you is not a demo.
>
> Everyone else predicts the train. **We answer the passenger.**

---

## The question you will definitely be asked

**"How is this better than Where Is My Train, or just Googling the train number?"**

Thirty-second answer, in the room:

> Those tools tell you **where the train is now**. That is a read of the
> present. But the decision — which train to book — happened three days *ago*,
> when there was no live status to read, because the train hadn't run yet.
> Live status is the answer to a question you only get to ask once it is too
> late to act on it.
>
> And even on the day: they hand you "ninety minutes late." RailDrishti hands you
> "seventy-one percent chance you miss your 8:30 gate," which already includes
> your forty-minute last mile — and tells you which of the other eleven trains
> is the better bet. One is a measurement. The other is a decision.

The three separations, if pressed:

| | live-status apps | RailDrishti |
| --- | --- | --- |
| **Question** | where is this train | will I clear my gate |
| **When it helps** | after departure | at booking, ≥72 h out — and after |
| **Output** | a minute count, one train | calibrated probability, corridor ranked |

Supporting points, strongest first:

1. **The advance tier has no competitor.** At booking time there is no live
   delay to show. We serve that window from a leak-free per-train exceedance
   rate — "missed a 60-minute buffer on 12 of its last 40 runs." Live apps have
   no memory of a train's record; they only know its present.
2. **Deadline arithmetic is ours, not the user's.** They publish an arrival
   time and leave you to subtract the last mile and guess the variance.
3. **Comparison, not lookup.** You check trains one at a time. We rank all
   twelve on the corridor by the single number that decides the booking.
4. **We explain a change rather than replace a number.** "Was 18%, now 71% —
   this train left Kanpur 80 minutes down."

**Concede this, early and plainly** — it is more convincing than resisting it:

- For *"where is my train right now"*, those apps are better, and we do not
  compete. RailDrishti **consumes** the same live state via RailRadar.
- Our live tier is deliberately a thin layer on that signal: persistence plus a
  per-train empirical remaining-delay distribution, because we tested a model
  there and **it lost**. So the live-tier claim is the deadline framing and the
  calibration, not better tracking.
- RailRadar's own `/journeys/plan` already returns a reliability and risk score.
  We do not wrap it — we build the distributions ourselves, conditioned on the
  user's deadline. Say so before a judge finds it.
- Scope today is the Lucknow–Delhi corridor, not the network.

---

## Delivery notes

- **Demo beat (inside 1:05–1:55).** December 2026 had 90× less fog than December
  2025 — five low-visibility hours against four hundred and fifty. A live demo
  shows nothing. **Use the fog replay** of a real December 2025 night, and say
  out loud that it is a replay of recorded data, never a simulation.
- **If asked whether the fog number is a measurement** — no, and lead with that.
  It is an Open-Meteo model estimate. The UI says so too.
- **If asked for accuracy** — AUC 0.80–0.84, Brier 0.138–0.183 against a base
  rate of 0.188–0.249, and name the baseline. Never say "94% accurate"; that
  metric is undefined.
- **Cut first if long:** the calibration sentence at 1:50. Keep "it lost, so we
  shipped the baseline" — that is the differentiator.
- **Thirty seconds spare?** Add: calibration below 30 minutes is over-confident,
  so RailDrishti only quotes 60-minute thresholds and above.
