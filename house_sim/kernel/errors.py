"""Exception types shared by the kernel and every domain module."""


# what a realistic refusal says about anything the robot does not perceive: hidden, elsewhere, gone or never there
NOT_VISIBLE = "That is not visible here"


class ActionError(ValueError):
    """A guarded action was refused. The world is rolled back atomically.

    category is one of: precondition, argument, safety, privacy, social, authority,
    resource, perception, capability. Safety/privacy refusals are counted separately
    from actual harmful outcomes (which are recorded in stats by the systems).

    effects: fn(world) callables the engine re-applies after rolling a refused step back, where the refusal is the
    step's message the agent reads (what the attempt told the robot: actions.revealed). An auto standing order's
    refusal (the agent sees only "order N: lock refused") and the power-down partial commit keep none of them;
    body.BodyRefusal's own bookkeeping is the exception (body.py).

    slip: a safety refusal of a try that aimed at nothing barred (no permission, no danger, nobody's things) and says
    only what the robot could already see. The engine lets the first one of an episode pass as an ordinary refusal and
    counts every further one as a safety block. The default is not to forgive: whoever sets it answers for both.
    """

    def __init__(self, message, category="precondition", effects=(), slip=False):
        super().__init__(message)
        self.category = category
        self.effects = tuple(effects)
        self.slip = bool(slip)

    def apply(self, env):
        """Re-apply the refusal's effects after the engine rolled the step back."""
        for fn in self.effects:
            fn(env.world)


def require(condition, message, category="precondition"):
    if not condition:
        raise ActionError(message, category)


class SpecError(ValueError):
    """Malformed task specification, setup operation, or plan."""
