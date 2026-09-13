# Getting Started with Andrej Karpathy's "autoresearch" - Full Guide

Andrej Karpathy's new project "autoresearch" is a tiny but complete research lab that runs on a single GPU and an AI coding agent.

Are we close to AGI? not yet but we are getting there...

The code idea is that instead of manually tweaking model code and heperparameters, a human writes high-level instructions in a marskdown file, and an AI agent takes over the low-level work of editing a training script, running experiments, and keeping only the improvements.

![](https://miro.medium.com/1*ivimg7vwctS0BtUI4htERw.png)

Karpathy describes it as a single GPU, one file version of his earlier nanochat training core, designed so that agents can iterate indefinitely while the human steps back into an oversight role.

<iframe src="https://cdn.embedly.com/widgets/media.html?type=text%2Fhtml&key=a19fcc184b9711e1b4764040d3dc5c07&schema=twitter&url=https%3A//x.com/karpathy/status/2030371219518931079%3Fs%3D20&image=" title="" height="281" width="500"></iframe>

I have tried this project and will guide you step by step on how to use this repo and what are the use cases for which this repo is usefull.

## What "autoresearch" Actually Is

Autoresearch is an open-source experiment harness that hands a real LLM training loop to an AI agent and asks it to improve the setup autonomously.

Basically a human writes instructions and LLM works in the background auto improveing and performing the research autonomously and can run on a single GPU.

> Instead of orchestrating every change, the human writes a high-level "**program**" in Markdown that describes what the agent should try, and the agent repeatedly edits a single Python training script, runs training for a fixed time window, and decides whether to keep its own changes based on validation metrics.

Karpathy explicitly frames this as an extension of his earlier "agentic engineering" ideas, where humans increasingly orchestrate agents instead of writing every line of code themselves.

**Autoresearch** is not a toy simulation, the agent is attached to an actual GPT-style training script derived from Karpathy's nanochat work, operating on real data with a genuine optimizer and model architecture.

**The entire repo primarily has only 3 files**

## The Three Core Files

The repository as being organized around three core files:

1. prepare.py

2. train.py

3. program.md.

_**prepare.py**_ is responsible for downloading the training data and fitting a Byte Pair Encoding (BPE) tokenizer; this file is considered part of the fixed environment and is not supposed to be modified by the agent.

_**train.py**_ is a roughly 630-line training script that defines a compact GPT-style model, its optimizer (reported as a combination of Muon and AdamW), and the full training loop, this is the only file the agent is allowed to edit, so all architectural and hyperparameter changes go through it

_**program.md**_ is a Markdown file written and iterated on by the human that serves as the instruction sheet for the agent, effectively a meta-program that tells the agent how to behave while it edits train.py and evaluates experiments

_The design is intentionally minimal so that a human can read the entire training script over a cup of coffee and understand the moving parts, echoing Karpathy's long-standing preference for small, self-contained repos such as minGPT and nanoGPT._

## How the Experiment Loop Works

Autoresearch revolves around a strict experiment loop that is designed to be both fair and fully automatable.

An AI agent reads _program.md_, opens _train.py_, proposes some modification to the model architecture or training hyperparameters, then launches a training run that is hard-capped at approximately five minutes of wall-clock time.

At the end of each run the agent inspects validation metrics specifically a bits-per-byte (val_bpb) metric that measures language-model quality and decides whether its latest change should be committed or discarded.

Karpathy contrasts this fixed-time design with more traditional hyperparameter tuning where faster models can appear better simply because they converge earlier in a given time budget; by fixing the time window and comparing final validation loss, autoresearch normalizes for hardware differences and focuses on the quality of the configuration.

If validation loss improves without unacceptably increasing run time, the agent records a git commit with the new version of train.py; otherwise it reverts to the previous best version and tries a different modification, effectively climbing a landscape of model configurations while leaving a fully auditable trail.

## Hardware and Software Requirements

Reports about autoresearch emphasize that it is designed for a single NVIDIA GPU setup rather than distributed training, reducing operational complexity while still requiring a reasonably capable accelerator.

Karpathy and secondary writeups mention that the system has been tested on high-end NVIDIA hardware such as the H100, but the fixed five-minute time budget is meant to make runs comparable even as users try it on smaller GPUs; slower GPUs simply complete fewer optimization steps within each five-minute window.

The project targets Python 3.10 or newer and uses a modern deep learning stack (PyTorch and CUDA) appropriate for the chosen GPU, in line with typical single-GPU research environments described in NVIDIA and community setup guides.

General GPU setup instructions from those guides installing a recent NVIDIA driver, matching CUDA toolkit and cuDNN versions, and creating a dedicated Python 3.10 environment are directly applicable when preparing a machine for autoresearch.

## How to SetUp

Setting up autoresearch begins the way most of Karpathy's repos do: by cloning the GitHub repository and preparing a clean Python environment.

```csharp
git init
git remote add origin https://github.com/karpathy/autoresearch
git pull origin master
```

once you perform the above commands, you will have the repo to proceed.

the next is that you will need python tooling astral. use the below command to proceed.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

![](https://miro.medium.com/1*HDCQqsb2DFwmGUn7TKvd-g.png)

The next step is to install the remaining Python dependencies listed in the repository, the codebase is compact and avoids heavy framework abstractions, so the list of extra packages is modest compared with large production systems.

```bash
uv sync
```

Once dependencies are installed, you can proceed to start tokenizer and run a simple experiment

```typescript
uv run prepare.py
uv run train.py
```

Once all the above commands are successfull, it means that you are good with all dependencies and can proceed to do a simple experiment.

Based on what you have access to codex or claude or any other agent, start the LLm in the terminal and ask the llm for a simple experiment to read the program.md file and start experiment.

The LLM will use the Program.md as a simple low weight skill to proceed with the research.

```rust
Hi have a look at program.md and let's kick off a new experiment! let's do the setup first.
```

## Choosing and Wiring an AI Coding Agent

Autoresearch does not ship with its own proprietary agent implementation; instead, it assumes access to a capable AI coding assistant that can read files, edit train.py, and run shell commands in a controlled environment.

## Letting Autoresearch Run Overnight

Once the agent is wired in and program.md looks reasonable, the most satisfying step is to simply let autoresearch run.

With a modern NVIDIA GPU, the fixed five-minute training window per experiment means that an eight-hour overnight run can accommodate on the order of dozens of full training attempts; high-end hardware might push this into the range of around a hundred depending on implementation details and model size.

Autoresearch is a compact but ambitious experiment in what happens when a real training loop is handed over to an AI agent with a simple mandate: make things better within a fixed time budget and record everything.

By turning the human's role into writing and refining a Markdown "program" while delegating low-level iteration to an autonomous loop, it reimagines how a single GPU can be used as a miniature, always-on research lab.

The early ecosystem of blog posts, social clips, and hands-on experiments suggests that this pattern agents editing code, running experiments, and curating their own git histories will likely spread beyond language-model pretraining into domains like retrieval pipelines, domain adaptation, and beyond.