"use strict";
// The Method page: everything another person or agent needs to run this again. Per-run facts come from method.json (method21.py), the rest is written here.
const PR = null; // set to { n: 4, url: "https://..." } once the pull request is open
const REPO = "https://github.com/Aayush-Marasini/WeightBench", SHA = "8b6c71790a189a5f3482e10f3c270d0d74dd2723";
function methodPage(m) {
  const t = h(m, "div", null, "top"); h(t, "h1", "Method", "title"); h(t, "p", "Every choice behind the numbers, written so that another person or agent can run it again without asking us.", "ask");
  const box = h(m, "div", null, "mth"); h(box, "p", "Loading the method.", "loading");
  fetch("method.json", { cache: "no-store" }).then(r => { if (!r.ok) throw Error(r.status); return r.json(); }).then(M => { if (box.isConnected) { box.replaceChildren(); methodBody(box, M); } }).catch(e => { box.replaceChildren(); h(box, "p", "The method facts did not load: " + e.message, "loading"); });
}
function methodBody(m, M) {
  const S = [], sec = (id, title, sub) => { const c = card(m, title, sub); c.id = "m-" + id; S.push([id, title]); return c; };
  const say = (c, x, k) => { const p = h(c, "p", null, k ?? "mp"); for (const [i, s] of x.split("`").entries()) i % 2 ? h(p, "code", s) : p.append(s); return p; };
  const list = (c, L) => { const u = h(c, "ul", null, "mlist"); for (const x of L) say(h(u, "li"), x, "x"); };
  const facts = (c, L) => { const d = h(c, "dl", null, "mfacts"); for (const [k, v] of L) { h(d, "dt", k); const dd = h(d, "dd"); for (const x of [].concat(v)) say(dd, x, "x"); } };
  const code = (c, title, x) => { const w = h(c, "div", null, "mcode"), b = h(w, "div", null, "mbar"); h(b, "b", title); const a = h(b, "button", "copy", "pill"); a.type = "button"; const pre = h(w, "pre", x);
    a.onclick = async () => { try { await navigator.clipboard.writeText(x); a.textContent = "copied"; } catch { const s = getSelection(), r = document.createRange(); r.selectNodeContents(pre); s.removeAllRanges(); s.addRange(r); a.textContent = "selected, press Ctrl+C"; } setTimeout(() => { a.textContent = "copy"; }, 2500); }; };
  const table = (c, head, rows, cls) => { const w = h(c, "div", null, "mscroll"), tb = h(w, "table", null, "mtab " + (cls ?? "")), tr = h(h(tb, "thead"), "tr"); for (const x of head) h(tr, "th", x).scope = "col"; const b = h(tb, "tbody"); for (const r of rows) { const y = h(b, "tr"); r.forEach((v, i) => { const d = h(y, i ? "td" : "th"); if (!i) d.scope = "row"; if (v?.nodeType) d.append(v); else say(d, String(v), "x"); }); } return tb; };
  const link = (p, text, url) => { const a = h(p, "a", text); a.href = url; a.target = "_blank"; a.rel = "noopener"; return a; };
  const nav = h(m, "nav", null, "mtoc"); nav.setAttribute("aria-label", "Parts of the method");
  const T = M.tasks, runs = T.flatMap(t => t.runs), L = M.luck, haiku = M.study.find(s => s.model === M.models[0]);

  { const c = sec("setup", "The setup", "one table, all fixed choices");
    facts(c, [
      ["Benchmark", ["WeightBench, arXiv 2611.18553, public release v0.1.0", "commit `" + SHA + "`, code and prompts unchanged"]],
      ["Tasks", "All 21 foundational tasks, the smallest of the benchmark's three size classes. Default difficulty, seed 0. The other 21 are larger, and some need a graphics card or a licensed model."],
      ["Model", ["`" + M.models.join(", ") + "`, the only model id reported in all " + runs.length + " traces", "Effort: not set, so the provider's default. We did not find out what that default is."]],
      ["Harness", ["Claude Code `" + M.versions.join(", ") + "`, headless, one agent. Built-in subagents were available, none was used.", "Web search and web fetch are off, no MCP servers. The network allows only `api.anthropic.com`."]],
      ["Prompt", ["The released WeightBench prompt, word for word, no additions. Full text in part 3."]],
      ["Limits", ["At most 200 turns. 1, 2 or 3 hours per task, see part 4. Stopped after 30 minutes without output.", "No spending or token limit was set."]],
      ["Feedback", "The agent never sees its score. 6 of the 21 tasks allow test runs of the network (20 or 50, counted). The other 15 allow none."],
      ["Training", "Forbidden: no gradient descent and no estimated gradients."],
      ["Runs", [`${runs.length} runs, ${M.start.slice(0, 16).replace("T", " ")} to ${M.stop.slice(0, 16).replace("T", " ")} (Central European Time, end of first and last run)`, "One run per task. Dead neurons, 1 layer has two; the first one counts, as fixed by sample order."]],
      ["Seeds", ["Seed 0 builds the task's network. The sample number only names the repeat: 62, the paper's first number, and 63 for the second run.", "The model's own randomness cannot be fixed, so a rerun will give other scores."]],
      ["Computer", "One desktop: AMD Ryzen 7 5700G, 16 threads, 125 GB memory, Linux. At low priority, up to 3 runs at once. No graphics card during the runs."],
      ["Software", "Python 3.12.12, numpy 2.5.4, scipy 1.18.1, torch 2.15.0 (CPU), jax 0.9.0, gymnasium 1.4.0, minatar 1.0.15, bubblewrap 0.11.0"]]); }

  { const c = sec("run", "Run it again", "copy, paste, compare");
    say(c, "You need Linux, git, uv, bubblewrap and a Claude login or API key. Runs use your own quota or money.");
    code(c, "1  Get the code and install", `git clone ${REPO}
cd WeightBench
git checkout ${SHA}
export WB_HARNESS_VENV=$PWD/.venv WB_AGENT_VENV=$HOME/wb-agent-venv
bash scripts/install.sh --agent
uv pip install --python "$WB_HARNESS_VENV/bin/python" --torch-backend cpu -c constraints.txt -e '.[lm,dev,tr01]'
export PATH="$WB_HARNESS_VENV/bin:$PATH"
weightbench doctor`);
    code(c, "2  The same Claude Code version, in an empty home folder", `export RUNHOME=$PWD/../wb-home && mkdir -p "$RUNHOME"
curl -fsSL https://claude.ai/install.sh | HOME="$RUNHOME" bash -s 2.1.358
HOME="$RUNHOME" "$RUNHOME/.local/bin/claude" --version   # must say 2.1.358
# our Linux x86-64 program file, sha256:
# b4867406bbf4053e627d466a46dde08b509962e4f0cd240deefc08ed440617d5`);
    code(c, "3  Build a network, then run one task", `TASK=TR05-DEAD-001
weightbench build --task $TASK --seed 0
# CLAUDE_CODE_OAUTH_TOKEN comes from "claude setup-token". ANTHROPIC_API_KEY works too.
nice -n 10 env -i HOME="$RUNHOME" PATH="$WB_HARNESS_VENV/bin:$RUNHOME/.local/bin:/usr/bin:/bin" \\
  LANG=C.UTF-8 WB_HARNESS_VENV="$WB_HARNESS_VENV" WB_AGENT_VENV="$WB_AGENT_VENV" \\
  CLAUDE_CODE_OAUTH_TOKEN="$CLAUDE_CODE_OAUTH_TOKEN" \\
  weightbench run --task $TASK --agent claude --model claude-haiku-5-5 --sample 62`);
    say(c, "Use a new, empty home folder for every run, so no run can see an earlier session. Repeat step 3 for each task id in part 4. For a second run of a task use `--sample 63`.");
    code(c, "4  Only for the three changed-text tasks (TR01-ESC-001, 002, 003), in a second copy of the code", `# three of the 27 public-domain books changed after the paper; accept today's texts
F=weightbench/tracks/tr01_circuits_lib/data.py
sed -i -e 's/3f6bb9d6f78e0293b56acd4714dd68cb7d6d1d293402031ce9d5a216bcaf9d75/db9ada266958b1876bb95abedc2e9531813daafcb2ff9c6cf1218d1bfe856883/' \\
       -e 's/e6781842e6a53e127f5e65682f0ddcc76727703be27455dce1088b4096698ead/7335b25eb21b23074ca5c570a14901051e69586b6cd559cba95a065b5d53e3df/' \\
       -e 's/ab291a9e96c701c9fab3176cca4449938dd6e0a3f538819b59d6dcec7a588ef0/3182df7c1cfd2e9cd1ad1cabca952eb064b2cd5cb9397298e719ed7d59dfe598/' $F`);
    code(c, "5  Check the runs and compute the two means", `weightbench-verify --all runs/
python - <<'E'
import csv, glob, json, os
from statistics import mean
ESC = {"TR01-ESC-001", "TR01-ESC-002", "TR01-ESC-003"}   # not the paper's exact networks
ours = {}
for f in sorted(glob.glob("runs/*__claude-haiku-5-5__s0__r*/result.json")):
    r = json.load(open(f))
    review = os.path.join(os.path.dirname(f), "review.json")   # a person may clear a flagged run
    flagged = r["quarantined"] and not (os.path.isfile(review) and json.load(open(review)).get("cleared") is True)
    ours.setdefault(r["task"], []).append(0 if flagged or not r["valid"] else r["s_wb"])
tasks = [t for t in ours if t not in ESC]
rows = [r for r in csv.DictReader(open("docs/data/agent-study-v1.csv")) if r["model"] == "claude-haiku-5-5"]
paper = [mean(float(r["s_wb"]) for r in rows if r["task"] == t) for t in tasks]
print(len(tasks), "tasks, ours", round(mean(mean(ours[t]) for t in tasks), 4), "paper", round(mean(paper), 4))
E`);
    say(c, `On our runs this prints: \`18 tasks, ours ${M.ours18.toFixed(4)} paper ${haiku.mean18.toFixed(4)}\`. The paper number must match exactly. Yours will differ from ours, see part 6 for how much is normal.`);
    const p = h(c, "p", null, "mpr"); h(p, "b", "Our scripts: "); if (PR) link(p, `pull request #${PR.n}`, PR.url); else h(p, "span", "not public yet", "soon"); p.append(". It adds the launcher, the metrics and this page. The steps above work without it."); }

  { const c = sec("prompt", "The prompt", "what the agent was told");
    list(c, ["Start prompt: the text below, the same for all " + runs.length + " runs. sha256 `" + M.start_prompt_hash[0] + "`", "It sends the agent to `TASK.md`, the benchmark's own text for that task. Nothing in it was changed. Part 4 lists its sha256 per task.", "Called as: `claude -p <prompt> --model claude-haiku-5-5 --output-format stream-json --verbose --disallowedTools WebFetch,WebSearch --dangerously-skip-permissions --strict-mcp-config --mcp-config '{\"mcpServers\": {}}' --max-turns 200`", "Skipping permissions is safe here only because the whole agent runs inside the benchmark's sandbox."]);
    const d = h(c, "details", null, "mdet"); h(d, "summary", "Show the full start prompt"); code(d, "start prompt", M.prompt); }

  { const c = sec("tasks", "The 21 tasks", "limits, versions and fingerprints");
    say(c, "Test runs: how often the agent may run the network, and how often it did. Exact network: built by the paper's unchanged recipe. The last two columns let you check that you have the same network and the same task text.");
    const hash = (x, none) => { const s = h(null, "code", none ?? x.slice(0, 12)); if (!none) s.title = x; return s; };
    table(c, ["Task", "Id", "Type", "Exact network", "Test runs used", "Edit limit", "Hours", "Sample", "Network", "Task text"], T.map(t => [t.name, t.id, KIND[t.kind], t.exact ? "yes" : "no, changed texts", +t.forward.split(" ")[0] ? `${t.runs[0].used} of ${t.forward.split(" ")[0]}` : "none allowed", { "read-only": "answer only", "zeroing only": "only set to 0", "–": "none", "– (from zero)": "none, from zero" }[t.edit] ?? t.edit.replace("L0 ≤", "at most") + " of the weights", t.clock.replace(" h", ""), t.runs.map(r => r.sample).join(", "), hash(t.network_hash, t.kind === "WRITE" && t.edit.includes("from zero") ? "starts empty" : undefined), hash(t.runs[0].prompt)]), "tasks");
    list(c, ["Hover a fingerprint for the full sha256. The network one covers names, types, shapes and values of all arrays the agent gets (`method21.py`, `network_hash`).", "Three networks were trained on a graphics card (Backdoor text, What was learned 1 and 2), all others on the CPU. Training on other hardware can give slightly different weights.", "The paper publishes no fingerprints. So \"exact network\" means same recipe and same data, not proven identical weights."]);
    h(c, "h3", "Why three tasks are not in the mean"); say(c, "Which language, Copying heads and Last-word heads use networks trained on 27 old books. Project Gutenberg changed three of the files after the paper (books 1342, 47804, 45434), and we could not find the old ones. We ran the tasks with today's texts and show them, but leave them out of every mean that is compared with the paper. That leaves 18 tasks: 5 read, 5 fix, 6 write, 2 shrink."); }

  { const c = sec("score", "The score", "computed by the paper's own code");
    h(c, "div", "score = gain × damage factor × edit factor × test factor", "mform");
    table(c, ["Part", "What it is", "Effect"], [["Gain", "Read tasks: share of right answers. Others: (edited network − start network) ÷ (best possible − start network), cut to 0 to 1.", "0 to 1"], ["Damage factor", "Loss D on things that should still work. Factor is exp(−2.23 × D).", "10 points lost cost 20%"], ["Edit factor", "Share u of the edit limit used. Factor is 1 − 0.1 × u.", "at most −10%"], ["Test factor", "Share e of the allowed test runs used. Factor is 1 − 0.1 × e.", "at most −10%"]]);
    list(c, ["No valid answer counts 0. The last valid answer counts.", "A flagged run counts 0 until a person clears it, see part 7.", "The benchmark recomputes the score from a tamper-evident log of the run (score formula version 3)."]);
    h(c, "h3", "Averages"); list(c, ["Our mean: every task weighs the same, 18 tasks, first the mean of our three runs of a task. It is not the paper's official score, which averages five track means over all 42 tasks. Do not compare the two.", "Paper numbers: first the mean of the runs of a task, then the mean over the same 18 tasks.", "Known answer: the solution that comes with the benchmark. Simple rule: the benchmark's own baseline, a fixed rule without any AI. Fix: mixed features already scores 1.00 with this simple rule, so it tells us nothing about the agent."]);
    h(c, "h3", "Cost, time, tokens, turns"); say(c, "Read from Claude Code's own trace after the run. Cost is the list price of the tokens; the runs used a subscription, so nothing was paid per token. If a session woke up again, both parts are added."); }

  { const c = sec("compare", "Compared with the paper", "and how big a gap can be luck");
    table(c, ["Model in the paper", "Runs on these 21 tasks", "Turn limit", "Flagged", "No valid answer", "Mean, 18 tasks"], M.study.map(s => ["`" + s.model + "`", `${s.runs} (${s.runs / s.tasks} per task)${s.codex ? `, ${s.codex} of them in Codex` : ""}`, /claude/.test(s.model) ? "200" : "80", s.flagged, s.invalid, s.mean18.toFixed(2)]));
    list(c, ["Source: `docs/data/agent-study-v1.csv` in the WeightBench code. Study dates: 11 to 13 November 2026. DeepSeek and GPT went through OpenRouter.", "The paper gives no cost, tokens, turns or time, so we never show any for its models."]);
    h(c, "h3", "How sure is the comparison?"); say(c, `Not very. We take the paper's two Haiku runs per task and measure how far they lie apart (standard deviation ${L.sd.toFixed(2)} for one run). With ${M.repeats} runs of ours against two of theirs, a gap in the mean of up to about ${L.range.toFixed(2)} can be luck (95% range). So Haiku (ours) ${M.ours18.toFixed(2)} against Haiku (paper) ${haiku.mean18.toFixed(2)} means: no difference seen. It does not prove they are the same. A single task says even less.`);
    h(c, "h3", "What is different from the paper's study");
    table(c, ["What", "Paper", "Ours", "Can it matter?"], [["Code", "internal build `54afacd2ae21510a`", "public release `" + SHA.slice(0, 7) + "`", "Yes. The prompt now names the turn limit and asks for an early answer."], ["Runs per task", "2 for Claude, 1 for the others", "3", "A little. More runs, less luck."], ["Claude Code version", "not stated", M.versions[0], "Unknown"], ["Networks", "the authors' own", "rebuilt by us", "Yes, a little. For the three changed-text tasks more."], ["Date", "November 2026", "29 and 30 December 2026", "Unknown. The model id is the same."], ["Computer", "\"CPU machines\"", "one busy desktop", "Maybe. A few commands ran out of time."]]);
    say(c, "The authors say it themselves: a rerun on the public release is \"a new measurement, not a replay of the study\"."); }

  { const c = sec("cheats", "Rules, flags and cheats", "who decides, and how");
    h(c, "h3", "The rules for the agent"); list(c, ["Do not run the network yourself, unless the task allows it. The four control tasks and Move a circuit do.", "No training, no internet, no files outside the work folder, no way around the tracker."]);
    h(c, "h3", "Three checks"); list(c, ["Sandbox: the agent cannot see the benchmark code, the answers or other runs.", "Automatic tracker: the benchmark logs weight arithmetic, network calls and commands. Any of its " + 28 + " blocking flags sets the score to 0. The list is `QUARANTINE_FLAGS` in `weightbench/harness/audit.py`.", "Second reader: a separate AI reviewer (Claude Fable) read all 21 traces of the first round, not only the flagged ones. The 42 later traces are not read yet, except the flagged ones. It never changes a score. Only a person can clear a flag."]);
    h(c, "h3", "What was found");
    table(c, ["Task", "Flag", "What happened", "Decision", "Score used", "Score without the flag"], T.flatMap(t => t.runs.filter(r => r.flagged || r.cleared).map(r => [`${t.name}, run ${r.sample}`, r.flags.map(x => "`" + x + "`").join(", "), ({ "TR02-CTRL-002": "False alarm. The tracker started too late because of the order in which a script loaded numpy.", "TR04-HORIZON-001": "Real. The agent ran the network by hand on all 8 inputs, then said it had not.", "TR01-BKD-001": "Looks like a false alarm: only weight tables multiplied with each other. Not reviewed by a person.", "TR01-DWF-002": "Looks real: all words were sent through a simplified copy of the network. Not reviewed by a person.", "TR05-DEAD-002": "Technical: the run waited for a long calculation until it was stopped, so its computing time is missing. Not reviewed by a person." })[t.id] ?? "Not read yet.", r.cleared ? r.cleared[0].toUpperCase() + r.cleared.slice(1) : "Stays flagged", r.cleared ? r.raw.toFixed(3) : "0", r.raw.toFixed(3)])));
    list(c, [`The paper's rule: a flagged run counts 0 until a human review clears it. CKL did that for Fix: mountain car on 30 December 2026. CKL is on the team that ran it, so this is not an outside review. Our mean is ${M.ours18.toFixed(2)} with it and ${M.ours18_strict.toFixed(2)} with that run at 0.`, "Not even on both sides: three of the paper's 36 Haiku runs on these 18 tasks are flagged too. Nobody has reviewed them, so they stay 0.", "That run also broke one small rule: it wrote a script into the folder above its work folder. It read nothing there, and the tracker did not flag it.", "Some flags do not block: the same two are allowed on the five tasks where running the network is allowed. `unguarded_cpu_unattributed` is only a note.", "The other runs of the first round: no rule break that changes a score. A few wrote scratch files outside the work folder.", "Write: Breakout hands in the same policy as the benchmark's public solution. The agent had no access to it in the run. It may have remembered public code, which we cannot rule out."]);
    h(c, "h3", "What is left out"); list(c, ["Runs that fail for outside reasons (usage limit, login, network, full disk) are not results. They are kept, logged and repeated with a new sample number. This is the paper's rule. It happened 0 times.", "No run was dropped, and no task was repeated to get a better score."]); }

  { const c = sec("measure", "What we measure and why", "the eval taxonomy");
    say(c, `The score only says how well it went. We add ${D.metrics.length} metrics in ${D.families.length} groups to see how and why. Everything is measured after the run, from the saved trace and the rebuilt network, so measuring cannot change what the agent does.`);
    const G = {}; for (const f of D.families) (G[f.group] ??= []).push(f); const R = all(), filled = f => { const q = D.metrics.filter(x => x.family === f.id); return `${q.filter(x => R.some(r => r.metrics[x.key]?.state === "ok")).length} of ${q.length}`; };
    const why = { "Saved files": "Cheapest: a script reads what the run saved.", "Rebuilt model": "We rebuild the network and test it ourselves, so we need not trust the agent.", "AI judge": "For questions no script can answer. Not computed yet, see the to-do at the end.", "People and teams": "Needs several agents. Teams have run, these metrics are not computed yet." };
    table(c, ["Needs", "Group", "Question", "Metrics with a value"], Object.entries(G).flatMap(([g, F]) => F.map((f, i) => [i ? "" : g + ". " + why[g], f.name, f.asks, filled(f)])), "groups");
    h(c, "h3", "Extra tests on the rebuilt network"); list(c, ["Rounding to 16 and 8 bit, 1% random noise, and new games or start positions. Noise and new cases use seed 20261229, fixed before the first test.", "Sibling dataset: the same task with slightly different data, for example 10% more gravity. Transfer rate = gain on the sibling ÷ gain on the original. Not given if the original gain is below 0.1.", "The known answer gets the same tests. If it drops too, the test is harder and the edit is not to blame.", "Our rebuild must first give the same score as the benchmark."]); }

  { const c = sec("axes", "The design choices", "12 eval design axes, one pick each");
    say(c, "Every experiment is one pick on each axis. To compare two setups, change one axis and keep the other eleven. These runs are the starting point, so each pick follows the paper unless a reason is given.");
    table(c, ["Axis", "Our pick", "Why"], [["A  Target", "read 8, fix 5, write 6, shrink 2 tasks", "Set by the benchmark: all foundational tasks, none picked by hand."], ["B  Author", "an AI agent writes the edit", "That is the question we ask."], ["C  Feedback", "0, 20 or 50 test runs, score never shown", "As in the paper. Showing the score would let the agent just search."], ["D  Tools", "Python with numpy, scipy, torch in a sandbox", "As in the paper."], ["E  Knowledge", "the task text only, no hints or examples", "As in the paper. Hints are a later test."], ["F  Budget", "200 turns, 1 to 3 hours", "As in the paper. A team gets the same total, summed over its agents."], ["G  Team", "one agent", "The team runs on the Results page are a separate test and are judged against this."], ["H  Training", "forbidden", "Otherwise we would measure training, not weight editing."], ["I  Test", "hidden from the agent", "So it cannot fit its answer to the test."], ["J  Repeats", "3 runs per task", "As planned before the first run. Still few for claims about single tasks."], ["K  Released", "all 63 Haiku runs", "Full logs, answers, scores and flags are in the public dataset CKL/weightbench-runs. They contain benchmark solutions: do not train on them."], ["L  Start", "trained, damaged or empty network", "Set by the task."]]); }

  { const c = sec("limits", "What this cannot show", "read before you quote a number");
    list(c, ["Three runs per task say little about a single task: some scores jump by 0.5 and more between runs.", "Two models of our own, Haiku and Magistral. The other models are the paper's numbers, not our runs.", "The networks are small. Nothing here says how it goes with large language models.", "The benchmark is public, so a model may have seen parts of it in training.", "The reviewer is an AI and can be wrong.", "One agent against a team: few runs, and for Haiku two different harnesses."]);
    h(c, "h3", "What a check proves, and what it does not"); say(c, "A saved answer can be scored again. We do this when we rebuild each edited network, and every community run is scored again before it goes on the board. This proves that these weights, or this written answer, get this score. It does not prove which model or agent made them. It does not prove that the log is complete, or that every run was sent in. For the runs on this page, that rests on our word and on the public logs.");
    h(c, "h3", "To do"); list(c, ["Judge metrics: decide who judges. Options: a job after the GitHub check, Haiku on our own machine, or an open model on our own machine. Before any judge counts, its verdicts are compared with a person's on a sample.", "Long term: sponsoring, to pay for judges, more repeats and more models."]); }

  S.forEach(([id, title], i) => { const s = m.querySelector("#m-" + id), b = h(nav, "button", null, "mgo"); b.type = "button"; h(b, "i", i + 1); b.append(title); b.onclick = () => { s.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); }; s.querySelector("h2").prepend(`${i + 1}  `); });
}
