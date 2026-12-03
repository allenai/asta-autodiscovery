import argparse
import os

#: Environment variables read when a model flag is not given on the command line.
#: ``AUTODISCOVERY_MODEL`` is the one required choice -- there is no built-in
#: default model. The per-role variables are optional overrides; the belief and
#: vision roles fall back to the main model, and the embedding role is only
#: needed for ``--dedupe``.
MODEL_ENV = "AUTODISCOVERY_MODEL"
BELIEF_MODEL_ENV = "AUTODISCOVERY_BELIEF_MODEL"
GENERATOR_MODEL_ENV = "AUTODISCOVERY_GENERATOR_MODEL"
VISION_MODEL_ENV = "AUTODISCOVERY_VISION_MODEL"
EMBEDDING_MODEL_ENV = "AUTODISCOVERY_EMBEDDING_MODEL"

#: Shared help text so every model flag documents the same litellm convention.
MODEL_FLAG_HELP = (
    "Model to use for {role}, as litellm's <provider>/<model> "
    "(e.g. openai/gpt-5.4-mini, anthropic/claude-sonnet-5, vertex_ai/gemini-3.8-flash, "
    "github_copilot/claude-haiku-4.5). The provider prefix is required. "
    "Defaults to ${env}{fallback}."
)


def model_from_env(var: str) -> str | None:
    """Return the model named by an environment variable, or None if unset/blank."""
    value = os.environ.get(var, "").strip()
    return value or None


def _nonnegative_float(value: str) -> float:
    """An argparse type: a float of 0 or more."""
    number = float(value)
    if number < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {value}")
    return number


def _nonnegative_int(value: str) -> int:
    n = int(value)
    if n < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {n}")
    return n


def add_agent_prompt_arguments(target: argparse._ActionsContainer) -> None:
    """Add the flags that adjust the experiment agents' prompts and review loop.

    Shared by the engine's :class:`ArgParser` and the ``auto-discovery`` CLI.

    Args:
        target: An ``argparse`` parser or argument group.
    """
    target.add_argument(
        "--prompt_dir",
        type=str,
        default=None,
        help=(
            "Directory of per-agent system-prompt changes. For each of experiment_generator, "
            "experiment_programmer, experiment_code_analyst, experiment_reviewer and "
            "experiment_reviser (and context_writer, context_classifier and context_auditor, which "
            "build the context from --input), <agent>.md is appended to the built-in prompt and "
            "<agent>.replace.md replaces it. Any other .md file is an error."
        ),
    )
    target.add_argument(
        "--sandbox_package",
        action="append",
        default=None,
        metavar="REQUIREMENT",
        help=(
            "Extra pip package for the code sandbox, installed in addition to the built-in list "
            "(process and modal backends). Repeat for several, e.g. --sandbox_package rpy2 "
            "--sandbox_package 'lifelines>=0.29'. Not used by the codex or claude_agent harness."
        ),
    )
    target.add_argument(
        "--harness",
        choices=["native", "codex", "claude_agent"],
        default="native",
        help=(
            "What implements each experiment plan: native (AutoDS's own programmer, executor and "
            "analyst agents), codex (the OpenAI Codex CLI) or claude_agent (the Claude Agent SDK). "
            "AutoDS's reviewer, reviser, generator and belief scoring are the same for all of them "
            "(default: native)"
        ),
    )
    target.add_argument(
        "--harness_model",
        default=None,
        help="Model for an external harness, e.g. openai/gpt-6-sol or anthropic/claude-sonnet-5-5 (default: --model)",
    )
    target.add_argument(
        "--experiment_max_usd",
        type=_nonnegative_float,
        default=4.5,
        help=(
            "What one experiment may spend, in USD, before an experiment with a blocking problem "
            "stops being revised, re-run and re-reviewed. Revisions stop at this or at "
            "--max_revisions, whichever comes first, and as soon as the reviewer finds nothing "
            "blocking. One still blocked after that is kept but marked unsuccessful, so it is not "
            "scored. An experiment whose models report no price is bounded by --max_revisions "
            "alone (default: 4.5, about a first attempt and three revisions in recent runs; 0 "
            "disables revision)"
        ),
    )
    target.add_argument(
        "--max_revisions",
        type=_nonnegative_int,
        default=3,
        help=(
            "How many times one experiment with a blocking problem may be revised, re-run and "
            "re-reviewed. Revisions stop at this count or at --experiment_max_usd, whichever comes "
            "first; it alone bounds an experiment whose models report no price (default: 3; 0 "
            "disables revision)"
        ),
    )


def add_model_arguments(target: argparse._ActionsContainer) -> None:
    """Add the model flags, with their environment fallbacks, to a parser or group.

    Shared by the engine's :class:`ArgParser` and the ``auto-discovery`` CLI so
    both resolve models identically. None of the flags has a built-in default;
    ``run.resolve_model_args`` enforces that a main model was chosen and fills
    the belief and vision roles from it.

    Args:
        target: An ``argparse`` parser or argument group.
    """
    target.add_argument(
        "--model",
        type=str,
        default=model_from_env(MODEL_ENV),
        help=MODEL_FLAG_HELP.format(
            role="all agents except the belief distribution agent (and the experiment generator when --generator_model is set)",
            env=MODEL_ENV,
            fallback="; one of the two is required",
        ),
    )
    target.add_argument(
        "--generator_model",
        type=str,
        default=model_from_env(GENERATOR_MODEL_ENV),
        help=MODEL_FLAG_HELP.format(
            role="the experiment generator, which proposes hypotheses and experiments",
            env=GENERATOR_MODEL_ENV,
            fallback=", else to --model",
        ),
    )
    target.add_argument(
        "--belief_model",
        type=str,
        default=model_from_env(BELIEF_MODEL_ENV),
        help=MODEL_FLAG_HELP.format(
            role="the belief distribution agent",
            env=BELIEF_MODEL_ENV,
            fallback=", else to --model",
        ),
    )
    target.add_argument(
        "--vision_model",
        type=str,
        default=model_from_env(VISION_MODEL_ENV),
        help=MODEL_FLAG_HELP.format(
            role="image analysis during code execution",
            env=VISION_MODEL_ENV,
            fallback=", else to --model",
        ),
    )
    target.add_argument(
        "--embedding_model",
        type=str,
        default=model_from_env(EMBEDDING_MODEL_ENV),
        help=MODEL_FLAG_HELP.format(
            role="deduplication embeddings",
            env=EMBEDDING_MODEL_ENV,
            fallback="; required only with --dedupe",
        ),
    )


class ArgParser(argparse.ArgumentParser):
    def __init__(self, group=None):
        super().__init__(description="Run AutoDS exploration")

        self.add_argument(
            "--dataset_metadata", type=str, required=True, help="Path to dataset metadata."
        )
        self.add_argument("--out_dir", type=str, required=True, help="Output directory for logs.")
        add_model_arguments(self)
        add_agent_prompt_arguments(self)
        self.add_argument(
            "--embedding_dimensions",
            type=int,
            help="Optional embedding dimensions override for models that support it.",
        )
        self.add_argument(
            "--user_query",
            type=str,
            help="Custom user query to condition experiment generation during exploration.",
        )
        self.add_argument(
            "--temperature",
            type=float,
            default=1.0,
            help="Temperature setting for all agents (except the belief agent). Should be set to None for OpenaAI o-series models.",
        )
        self.add_argument(
            "--belief_temperature",
            type=float,
            default=1.0,
            help="Temperature setting for the belief agent. Should be set to None for OpenaAI o-series models.",
        )
        self.add_argument(
            "--reasoning_effort",
            type=str,
            help="Reasoning effort for non-belief agent calls.",
            choices=["low", "medium", "high"],
            default="medium",
        )
        self.add_argument(
            "--belief_reasoning_effort",
            type=str,
            choices=["minimal", "low", "medium", "high"],
            default="low",
            help=(
                "Reasoning effort for belief model calls. "
                "Supports Gemini and reasoning-capable OpenAI models."
            ),
        )
        self.add_argument(
            "--continue_from_dir",
            type=str,
            help="Path to logs dir from a previous run to continue exploration from",
        )
        self.add_argument(
            "--continue_from_json",
            type=str,
            help="Path to mcts_nodes.json file to continue exploration from",
        )
        self.add_argument(
            "--n_experiments",
            type=int,
            help="Number of MCTS iterations (max_iterations)",
            required=True,
        )
        self.add_argument(
            "--batch_size",
            type=int,
            default=2,
            help="Number of nodes to select for expansion in a single iteration",
        )
        self.add_argument(
            "--n_threads",
            type=int,
            default=2,
            help="Number of threads to use for parallel node expansion",
        )
        self.add_argument(
            "--k_experiments", type=int, default=8, help="Branching factor for experiments (>= 1)"
        )
        self.add_argument(
            "--allow_generate_experiments",
            action=argparse.BooleanOptionalAction,
            default=True,
            help="Allow nodes to generate new experiments on-demand",
        )
        self.add_argument(
            "--n_belief_samples",
            type=int,
            default=5,
            help="Number of samples for belief distribution evaluation",
        )
        self.add_argument(
            "--timestamp_dir",
            action=argparse.BooleanOptionalAction,
            default=True,
            help="Create timestamped directory for logs",
        )
        self.add_argument(
            "--exploration_weight",
            type=float,
            help="Exploration weight for UCB1 selection method",
            default=2.0,
        )
        self.add_argument(
            "--dataset_metadata_type",
            type=str,
            choices=["asta", "dbench", "blade", "ai2"],
            default="asta",
            help="Type of dataset metadata format (asta, dbench, blade, or ai2)",
        )
        self.add_argument(
            "--work_dir", type=str, required=True, help="Working directory for agents"
        )
        self.add_argument(
            "--delete_work_dir",
            action=argparse.BooleanOptionalAction,
            default=True,
            help="Delete the work directory after exploration",
        )
        self.add_argument(
            "--beam_width", type=int, default=8, help="Beam width for beam search selection method"
        )
        self.add_argument(
            "--use_beam_search",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="Use beam search selection method",
        )
        self.add_argument(
            "--mcts_selection",
            type=str,
            choices=["ucb1", "beam_search", "pw", "pw_all", "ucb1_recursive"],
            default="pw",
            help="Selection method to use in MCTS (UCB1, beam search, progressive widening, progressive widening with all nodes)",
        )
        self.add_argument("--pw_k", type=float, help="Progressive widening constant k", default=1.0)
        self.add_argument(
            "--pw_alpha", type=float, help="Progressive widening exponent alpha", default=0.5
        )
        self.add_argument(
            "--k_parents",
            type=int,
            default=10,
            help="Number of parent levels to include in prompts (None for all)",
        )
        self.add_argument(
            "--implicit_bayes_posterior",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="Whether to use the belief samples with evidence as the direct posterior or to use a Bayesian update that explicitly combines it with the prior.",
        )
        self.add_argument(
            "--surprisal_width",
            type=float,
            default=0.2,
            help="Minimum difference in mean prior and posterior probabilities required to count as a surprisal.",
        )
        self.add_argument(
            "--belief_mode",
            type=str,
            choices=["boolean", "boolean_cat", "categorical", "categorical_numeric", "gaussian"],
            default="boolean_cat",
            help="Belief elicitation mode",
        )
        self.add_argument(
            "--use_binary_reward",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="Use binary reward for MCTS instead of a continuous reward (belief change)",
        )
        self.add_argument(
            "--dedupe",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="Run deduplication after MCTS",
        )
        self.add_argument(
            "--only_save_results",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="Only save results without running MCTS",
        )
        self.add_argument(
            "--experiment_first",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="Generate experiments before hypotheses",
        )
        self.add_argument(
            "--code_timeout",
            type=int,
            default=30 * 60,
            help="Timeout for code execution in seconds",
        )
        self.add_argument(
            "--backend",
            type=str,
            choices=["local", "process", "modal"],
            default="process",
            help="Code execution backend: local (subprocess sharing this environment), process (isolated subprocess, default), or modal (Modal sandbox)",
        )
        self.add_argument(
            "--use_modal_sandbox",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="Deprecated: use --backend modal instead",
        )
        self.add_argument(
            "--bucket_path",
            type=str,
            help="GCS bucket path for Modal sandbox (e.g., gs://example-bucket/discoverybench/)",
        )
        self.add_argument(
            "--datalib_dir",
            type=str,
            action="append",
            default=[],
            help=(
                "A read-only data-library directory available to the run, in addition to "
                "(or instead of) the datasets in --dataset_metadata. Repeatable. Its "
                "README.md, if any, describes it to the agents."
            ),
        )
        self.add_argument(
            "--run_eda",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="Run EDA as part of the initial experiment",
        )
        self.add_argument(
            "--n_warmstart",
            type=int,
            default=0,
            help="Number of initial experiments to run after data loading before using MCTS",
        )
        self.add_argument(
            "--use_online_beliefs",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="Use online beliefs conditioned on past surprisals",
        )
        self.add_argument(
            "--evidence_weight",
            type=float,
            default=2.0,
            help="Weight for the experimental evidence when computing posterior beliefs",
        )
        self.add_argument(
            "--kl_scale",
            type=float,
            default=5.0,
            help="Normalization factor for KL divergence in the reward function",
        )
        self.add_argument(
            "--reward_mode",
            type=str,
            choices=["belief", "kl", "belief_and_kl"],
            default="belief",
            help="Reward mode for MCTS (belief change, KL divergence or both)",
        )
        self.add_argument(
            "--warmstart_experiments",
            type=str,
            help="Path to JSON file containing a list of warmstart experiments to run before MCTS",
        )
        self.add_argument(
            "--agent_usage_mode",
            type=str,
            choices=["per_response", "summary_delta"],
            default="per_response",
            help=(
                "How to track agent chat usage. "
                "'per_response' records one usage event per AG2 model response "
                "(includes detailed usage payloads when available); "
                "'summary_delta' uses AG2 usage-summary deltas as an explicit fallback."
            ),
        )
