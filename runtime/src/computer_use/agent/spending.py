"""What a run started with a budget has used of it: the model calls and the cost of its turns and tasks together."""

from computer_use.agent.trajectory import Trajectory
from computer_use.config import Budget
from computer_use.prompts import notes


class Spending:
    """A run's budget and what the logs it follows have used. The agents' limits count each call as it is made
    (`call`), one tried again included once; what it cost is known once its reply is logged, auto review and web searches included, so agents at work
    side by side can pass the budget by the calls they have under way. A call a stop cut off adds no cost."""

    def __init__(self, budget: Budget):
        self.budget = budget
        self.calls = 0
        self.logs: list[Trajectory] = []

    def follow(self, log: Trajectory) -> None:
        self.logs.append(log)

    def call(self) -> None:
        self.calls += 1

    @property
    def cost(self) -> float:
        """US dollars at list prices; a model without one counts as free, so the server takes no ceiling for it."""
        return sum(sum(each["cost"].values()) for log in self.logs for each in log.by_agent() if each["cost"])

    @property
    def spent(self) -> bool:
        return self.calls >= self.budget.calls or (self.budget.cost is not None and self.cost >= self.budget.cost)

    def told(self) -> str:
        return notes.run_used(self.calls, self.budget.calls, self.cost, self.budget.cost)
