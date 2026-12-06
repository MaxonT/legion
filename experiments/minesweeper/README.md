# minesweeper

A team clears one shared Minesweeper board: `team.yaml` runs N agents (default 4), `solo.yaml` one,
on the same board and plumbing, token-matched (below). Each agent is a Trial of a `-world` task
of the private minesweeper dataset (`HuggingFaceSwarms/minesweeper`, pinned by
`MS_TASK_REVISION`) in its own E2B sandbox; one worker and the controller run on HF Jobs.

The board is a game service (the dataset's `world/serve.sh`, standard library Python) in one
trusted CPU job you start first, in the run's network group, with no exposed port. Agents play it
with the task's `ms` command (`ms board`, `ms reveal X Y`, `ms flag X Y`, `ms unflag X Y`,
`ms status`), which calls `$WORLD_URL`: the worker's gateway, which adds the agent's own seat
credential (docs/world.md, "Env worlds"; `agent-00K` is seat K-1). The minefield never enters a
sandbox. There are no turns and no reveal cap: agents act whenever they like, and a reveal of a
cell a teammate opened since the agent last looked counts as a collision. A mine shows `*` and
play goes on (`on_mine = continue`).

- **Reward** (each Trial): 1 if the game is won. The service signs every answer's receipt with
  `MS_RECEIPT_KEY`; `ms` keeps the latest at `/ms/receipt.json`, Harbor carries it to the
  task's separate verifier, which holds the same key (`task.secrets`). An agent that stopped
  before the game ended keeps a receipt that says so.
- **Result of record**: the service's export, `result.json` (won, cleared share, seconds and
  looks to clear, reveals, certain and guessed reveals, collisions, stale reveals, mine hits by
  kind, flags, per player) and `events.jsonl` (every action), written to
  `$BUCKET_ID/minesweeper/$RUN_NAME/` when the game ends and when the job stops.
- **Stopping**: once the game is over every `ms` answer says so and the loop prompt tells agents
  to stop; `loop.while.max_rounds` bounds the rest. `stop_on_success` is not available: its check
  needs a compose sidecar, which sandboxes do not have. The world job stops itself `MS_DRAIN_S`
  (900) seconds after the game ends.

**Token-matched.** Each team agent may spend `AGENT_OUTPUT_TOKENS` (X = 65,536) output tokens,
thinking included; the solo agent may spend the team's total, `SOLO_OUTPUT_TOKENS` (4X =
262,144), with 10 rounds instead of 6 and 90 instead of 45 minutes (both counted from the first
turn) to spend it, as the s3-maze token-matched set did. Pi clamps each call to what is left and
the gateway refuses calls past the cap. Why X = 64k: a 9 x 9 game takes one agent roughly 15-50
model calls of 1-5k output tokens with Qwen3.8-27B thinking, so 4X (262k) covers a solo game
at the top of that range and the team's 4 x 64k leaves room for board posts and collisions. A
12 x 12 board takes about twice the moves, so there the cap starts to bind. Set both variables
to change X (keep SOLO = 4 x AGENT). Another model: `MODEL=Qwen/Qwen3.5-9B PRICE_IN=0.10
PRICE_OUT=0.15 PRICE_CACHED=0.10` (deepinfra; it thinks by default).

`team.md` asks agents to claim cells on the board before revealing them; remove `team_file` for
the neutral condition. The dataset's other flavour, `ms-…-sNN` (no `-world`), puts the board in
the task's own sidecar for plain `harbor run` on docker or podman.

**Needs**

- `HF_TOKEN`: Jobs permission, bucket create/write and Space create/write access in your
  personal account, and read access to the task dataset (it starts the jobs; the world job mounts
  the dataset with it; the worker deploys the board's Space).
- `HF_INFERENCE_TOKEN`: inference only; only the workers' gateways hold it, never a sandbox.
- `E2B_API_KEY`: your E2B key; the worker starts the sandboxes with it.
- `MS_ENV_SECRET`, `MS_RECEIPT_KEY`: new for each run (`openssl rand -hex 24`). The first seeds
  every seat's credential (workers and the world job); the second signs and checks receipts
  (the world job and the verifiers). Neither reaches an agent.
- `MS_DATASET` (default `HuggingFaceSwarms/minesweeper`, private), `MS_TASK_REVISION` (default:
  the pinned commit), `MS_TASK` (a `-world` task, default `ms-9x9m10-s00-world`), `RUN_NAME` (the swarm, the world
  job's network group and export folder), `BUCKET_ID` (`<your-username>/<name>`),
  `BOARD_SPACE` (team only: a fresh bare Space name per run). `legion init` writes every
  `${VAR}` of the spec into `run.env`. For another team size set `N` in both the launch and the
  world job (`-e N=...`): the world job's launcher reads the roster from the spec.

**Smoke** (2026-12-06, `ms-9x9m10-s00-world`, Qwen3.8-27B): the team of 4 won in 249 s of play for
$0.25 (18-34k output tokens per agent, 4 collisions), the solo in 691 s for $0.15 (54k); about 13
and 17 minutes from launch to release.

**Cost** (one 9 x 9 game, Qwen3.8-27B on deepinfra at $0.15 / $1.875 per 1M input / output):
the output caps bound router tokens at about $0.50 of output per run (4 x 64k = 262k tokens) plus
the input, which re-reads the growing context each call; `limits.budget_usd` (8 solo, 15 team)
is a backstop. E2B well under $1; HF Jobs (controller, worker and world job on CPU, about an
hour) well under $1. Qwen3.5-9B costs about a tenth of that in tokens.

**Launch** (team; for solo use `solo.yaml` as the spec and skip `BOARD_SPACE`)

Use an `hf` CLI whose `hf jobs run` has `--network-group` and `--network-alias`.

```sh
# 1. legion's wheel from this checkout, and the run folder
W=$(uv run scripts/publish-wheel.sh "hf://buckets/<your-username>/legion/dist")
export RUN_NAME=ms-team-1 MS_DATASET=HuggingFaceSwarms/minesweeper \
  MS_TASK_REVISION=b251b5ad97fd8f5f9c8230c66debc85cac94c2aa \
  MS_TASK=ms-9x9m10-s00-world BUCKET_ID=<your-username>/legion-runs BOARD_SPACE=ms-board-<random>
export MS_ENV_SECRET=$(openssl rand -hex 24) MS_RECEIPT_KEY=$(openssl rand -hex 24)
mkdir -p runs && rm -rf runs/ms-source && cp -R experiments/minesweeper runs/ms-source
mv runs/ms-source/team.yaml runs/ms-source/spec.yaml && rm runs/ms-source/solo.yaml
export E2B_API_KEY HF_INFERENCE_TOKEN    # the launch passes them to the controller as secrets
# the dataset is private: init and launch read it with git, so let git use HF_TOKEN (this shell only, nothing stored)
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.https://huggingface.co.helper
export GIT_CONFIG_VALUE_0='!f() { test "$1" = get && echo username=hf && echo "password=$HF_TOKEN"; }; f'
uv run legion init $PWD/runs/$RUN_NAME --from runs/ms-source --name $RUN_NAME
# 2. the world job, in the run's network group as `minesweeper` (the spec's upstream); nothing public
hf jobs run --detach --name $RUN_NAME-world --flavor cpu-basic --timeout 3h \
  --network-group $RUN_NAME --network-alias minesweeper \
  --secrets MS_ENV_SECRET --secrets MS_RECEIPT_KEY \
  -e MS_TASK=$MS_TASK -e MS_EXPORT_DIR=/out/$RUN_NAME \
  -v "hf://datasets/$MS_DATASET@$MS_TASK_REVISION:/job" \
  -v "${W%/*}:/wheel:ro" -v runs/$RUN_NAME/experiment:/spec \
  -v "hf://buckets/$BUCKET_ID/minesweeper:/out:rw" \
  python:3.12-slim bash -c 'set -e
    PIP_ROOT_USER_ACTION=ignore pip install -q uv
    mkdir /opt/deps && tar -xf /wheel/harbor-deps.tar -C /opt/deps
    echo "msgboard @ file://$(ls /opt/deps/msgboard-*.whl)" > /opt/deps/overrides.txt
    uv venv -q /opt/legion && uv pip install -q --python /opt/legion/bin/python /wheel/legion-*.whl \
      -c /opt/deps/constraints.txt --overrides /opt/deps/overrides.txt
    exec /opt/legion/bin/python -m legion.harbor.env /spec/spec.yaml -- bash /job/world/serve.sh'
# 3. the swarm, in the same group: a controller job starts too (docs/deploy-job.md)
LEGION_NETWORK_GROUP=$RUN_NAME LEGION_WHEEL_URL="$W" uv run legion launch --run "$PWD/runs/$RUN_NAME"
```

Calls made before the world job is up answer `upstream_unreachable`; `ms` retries for 30 s, so
start the world job first.

**Watch**

- `uv run legion --run "$PWD/runs/$RUN_NAME" status $RUN_NAME`: agents, turns, cost.
- `hf jobs logs <world job id>`: `minesweeper result: {...}` when the game ends; the export is in
  `$BUCKET_ID` under `minesweeper/$RUN_NAME/`.
- Rewards: `legion results` (docs/results.md) gives each Trial's reward and outcome.

**Stop**

```sh
LEGION_NETWORK_GROUP=$RUN_NAME uv run legion --run "$PWD/runs/$RUN_NAME" stop $RUN_NAME --interrupt --release
hf jobs cancel <world job id>   # if it has not ended itself after the drain
hf repos delete <your-username>/$BOARD_SPACE --repo-type space --yes   # team: the board Space
```

Another game needs a new world job (new `MS_ENV_SECRET` and `MS_RECEIPT_KEY`) and a new run.

**9B arms (base Qwen3.5-9B and the SwarmMath SFT), thinking off**

`team-vllm.yaml` and `solo-vllm.yaml` are `team.yaml` and `solo.yaml` on our own vLLM job,
because the router cannot turn Qwen3.5's thinking off. legion sends `enable_thinking: false`
only on vLLM chat (`api_format: vllm_chat_completions`), and Qwen3.5 has no `/no_think`.
`serve/serve-9b.sh` serves both models on one GPU job, sequentially started, with Qwen's
non-thinking sampling as the servers' defaults (temperature 0.7, top-p 0.8, top-k 20,
presence penalty 1.5; legion sends none). `serve/auth_shim.py` stands in front: the jobs proxy
drops `Authorization` (so vLLM's `--api-key` cannot work) and HF tokens cannot be made by API,
so the port is public and the gate wants a fresh random secret in the path:
`VLLM_URL=https://<job id>--8000.hf.jobs/<secret>/base/v1` (or `/sft/v1`, with
`MODEL=HuggingFaceSwarms/Qwen3.5-9B-SwarmMath-SFT-v01.08`). That URL is a secret: keep it in
the run's env only, and start every server with a new one.

```sh
S=$(openssl rand -hex 24)                     # new per server start; never print or commit it
SHIM_SECRET=$S hf jobs run --detach --name ms-9b-vllm --flavor a100-large --timeout 10h \
  --expose-public 8000 --secrets SHIM_SECRET \
  -v hf://buckets/HuggingFaceSwarms/swarm-sft-checkpoints/Qwen3.5-9B-SwarmMath/sft/v01.08/step-285:/model:ro \
  -v experiments/minesweeper/serve:/serve:ro \
  vllm/vllm-openai:v0.33.0 bash /serve/serve-9b.sh
# its log says `serve-9b: ready`; then per run: VLLM_URL=https://<job id>--8000.hf.jobs/$S/base/v1
hf jobs cancel <job id>                       # as soon as the runs end: it bills by the minute
```

**Slurm and podman**

The same task and specs run on Slurm workers with `environment.backend: podman` (the gateway then
runs in the worker process and containers reach it at `host.containers.internal`). Change, in a
copy of the spec: `compute` to the Slurm block of `experiments/s3-maze/team.yaml` (`kind: slurm`,
partition, cpus, mem, time); `environment.backend: podman` (drop `flavor`); the world's
`upstream` to `http://<host>:<port>` of a world process the worker's node can reach, started with
the same launcher (`MS_ENV_SECRET=... MS_RECEIPT_KEY=... MS_TASK=... MS_EXPORT_DIR=...
python -m legion.harbor.env spec.yaml -- bash <dataset>/world/serve.sh`), for example in its own
Slurm job on the cluster network; and keep `MS_RECEIPT_KEY` and `MS_ENV_SECRET` in the run's
secrets file (`legion init --secrets`). The board can stay a Space or become the worker's local
board (drop `space_id`, `private` and `transport`). The task images come from Docker Hub
(`python:3.13-slim-bookworm`): pull them through `mirror.gcr.io` with
`scripts/slurm/registries.conf`, as s3-maze does.
