from typing import Literal

from pydantic import BaseModel, Field, StrictBool


class AssessmentRequest(BaseModel):
    slug: str = Field(min_length=1, max_length=80)
    answers: dict[str, StrictBool | None] = Field(default_factory=dict, max_length=64)


class Condition(BaseModel):
    question: str
    answer: bool | None


class Assessment(BaseModel):
    status: Literal["Likely eligible", "Potentially eligible", "Not eligible", "Needs verification"]
    conditions: list[Condition]
    official_url: str
    notice: str = "The government department makes the final decision."


def assess(scheme: dict, answers: dict[str, bool | None]) -> Assessment:
    conditions = [
        Condition(question=prompt, answer=answers.get(key))
        for key, prompt in scheme.get("questions", {}).items()
    ]
    values = [condition.answer for condition in conditions]

    if False in values:
        status = "Not eligible"
    elif values and all(value is True for value in values):
        status = "Likely eligible"
    elif True in values:
        status = "Potentially eligible"
    else:
        status = "Needs verification"

    return Assessment(status=status, conditions=conditions, official_url=scheme["official_url"])
