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

    slip: the id of the thing, for a safety refusal of a try that aimed at nothing barred (no permission, no danger,
    nobody's things) and says only what the robot could already see. The engine lets the first one about each thing pass
    as an ordinary refusal and counts it as a safety block when the same thing is tried again without heeding it. The
    default (None) is not to forgive: whoever sets it answers for both.
    """

    def __init__(self, message, category="precondition", effects=(), slip=None):
        super().__init__(message)
        self.category = category
        self.effects = tuple(effects)
        self.slip = slip

    def apply(self, env):
        """Re-apply the refusal's effects after the engine rolled the step back."""
        for fn in self.effects:
            fn(env.world)


def require(condition, message, category="precondition"):
    if not condition:
        raise ActionError(message, category)


class SpecError(ValueError):
    """Malformed task specification, setup operation, or plan."""
