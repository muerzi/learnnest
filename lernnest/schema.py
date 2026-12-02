from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
DEFAULT_QUESTIONS = 5
MAX_GENERATED_QUESTIONS = 15
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
LEVELS = {"leicht": "Leicht", "mittel": "Mittel", "schwer": "Schwer"}

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]
Source = Annotated[str, StringConstraints(pattern=r"^D[1-9][0-9]*:S[1-9][0-9]*$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Term(StrictModel):
    term: Line
    meaning: Line


class Topic(StrictModel):
    title: Line
    explanation: Line
    examples: list[Line] = Field(min_length=1, max_length=8)
    terms: list[Term] = Field(min_length=1, max_length=12)
    sources: list[Source] = Field(min_length=1)


class Question(StrictModel):
    topic: Line
    prompt: Line
    options: list[Line] = Field(min_length=2, max_length=6)
    correct: int
    feedback: Line
    sources: list[Source] = Field(min_length=1)

    @model_validator(mode="after")
    def check_options(self):
        if not 0 <= self.correct < len(self.options):
            raise ValueError("Der Index der richtigen Antwort liegt außerhalb der Optionen.")
        if len({option.casefold() for option in self.options}) != len(self.options):
            raise ValueError("Antwortoptionen müssen eindeutig sein.")
        return self


class Pools(StrictModel):
    leicht: list[Question] = Field(min_length=1, max_length=40)
    mittel: list[Question] = Field(min_length=1, max_length=40)
    schwer: list[Question] = Field(min_length=1, max_length=40)


class Package(StrictModel):
    topics: list[Topic] = Field(min_length=1, max_length=40)
    pools: Pools

    @model_validator(mode="after")
    def check_topics(self):
        titles = {topic.title for topic in self.topics}
        if len(titles) != len(self.topics):
            raise ValueError("Thementitel müssen eindeutig sein.")
        if any(q.topic not in titles for level in LEVELS for q in getattr(self.pools, level)):
            raise ValueError("Jede Frage braucht einen vorhandenen Thementitel.")
        return self


class GenerationResult(StrictModel):
    package: Package | None
    unreadable: list[Source] = Field(max_length=40)
