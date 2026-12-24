"""What is stated of the pregnancy of each of a family's NIPTs (``family_analysis_pregnancies``):
its gestational age at sampling, and the circumstances that can make cell-free DNA misleading.

The facts are the analysis's (its key), as its package states them
(``coga_package.CogaPackage.pregnancy_facts``) or an analyst corrected them on the NIPT page. Each
import of the analysis gives it the facts of its own package once its datasets are in, so a package
that states none leaves them not stated (they can be of another blood sample), and an import that is
undone leaves them those of the data put back. An import never replaces facts an analyst saved; when
its package states others, or none, the delivery's check and the import say so
(``package_facts_not_taken``). Every change is a clinical audit event of the analysis
(``pregnancy_facts_set``).

What they mean for the test is ``pregnancy_population``'s: only shown, on the NIPT pages, on both
reports and in the signed record's ``pregnancy`` section.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.pregnancy import PregnancyFacts, PregnancyFactsUpdate, PregnancyOut
from .access_control import CurrentUser
from .analysis_scope import AnalysisNotNamed
from .clinical_audit_service import audit_actor, lock_clinical_audit_chain, record_clinical_event
from .family_analysis_types import analysis_type_of, pregnancy_of
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .family_package_common import PackageManifest
from .family_package_records import analysis_label
from .nipt import analysis_fetuses
from .pregnancy_population import CIRCUMSTANCE_WORDS, population_statement

PREGNANCY_ACTION = "pregnancy_facts_set"
PREGNANCY_CHANGED = (
    "The facts of this pregnancy were changed after you opened them; your change was not saved. "
    "Check the current facts and make the change again."
)
# The code of the warning of an import, or of a delivery's check, that leaves an analyst's facts.
PREGNANCY_FACTS_NOT_TAKEN = "package_pregnancy_facts_not_taken"
_NOT_TAKEN = (
    "An analyst saved facts of this pregnancy, and the package (pregnancy_facts) states others, or none. "
    "The import keeps the analyst's: check on the NIPT page that they are those of this blood sample."
)
_NOT_STATED = PregnancyFacts(gestational_age=None, circumstances=None)

_FACTS = text(
    """
    SELECT p.gestational_age, p.circumstances, p.set_by_analyst
    FROM family_analysis_pregnancies p
    JOIN families f ON f.id = p.family_id
    WHERE f.family_id = :family_identifier AND p.analysis = :analysis
    """
)
_SET_FACTS = text(
    """
    INSERT INTO family_analysis_pregnancies
        (family_id, analysis, gestational_age, circumstances, set_by_analyst)
    VALUES
        (CAST(:family_uuid AS uuid), :analysis, :gestational_age, CAST(:circumstances AS text[]), :set_by_analyst)
    ON CONFLICT (family_id, analysis) DO UPDATE
    SET gestational_age = EXCLUDED.gestational_age,
        circumstances = EXCLUDED.circumstances,
        set_by_analyst = EXCLUDED.set_by_analyst
    """
)


@dataclass(frozen=True, slots=True)
class _Held:
    facts: PregnancyFacts
    set_by_analyst: bool


async def _held(session: AsyncSession, family_identifier: str, analysis: str) -> _Held:
    row = (
        await session.execute(_FACTS, {"family_identifier": family_identifier, "analysis": analysis})
    ).one_or_none()
    if row is None:
        return _Held(_NOT_STATED, set_by_analyst=False)
    return _Held(
        PregnancyFacts(gestational_age=row.gestational_age, circumstances=row.circumstances), row.set_by_analyst
    )


def _facts_words(facts: PregnancyFacts) -> str:
    age = facts.gestational_age or "gestational age not stated"
    if facts.circumstances is None:
        return f"{age}, circumstances not stated"
    known = ", ".join(CIRCUMSTANCE_WORDS[circumstance] for circumstance in facts.circumstances)
    return f"{age}, {known or 'no special circumstances known'}"


async def _set_facts(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    analysis: str,
    held: _Held,
    facts: PregnancyFacts,
    set_by_analyst: bool,
    user: CurrentUser,
) -> None:
    """Give the analysis, whose facts are ``held``, the ``facts`` and record the change on the
    family's clinical audit trail; the same facts change and record nothing. The caller holds the
    family's audit chain since it read ``held``, and commits."""
    if facts == held.facts:
        return
    await session.execute(
        _SET_FACTS,
        {
            "family_uuid": family_uuid,
            "analysis": analysis,
            "set_by_analyst": set_by_analyst,
            **facts.model_dump(),
        },
    )
    await record_clinical_event(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        variant_id=None,
        actor=audit_actor(user),
        actor_id=user.id,
        action=PREGNANCY_ACTION,
        summary=f"Pregnancy facts of the {analysis_label(analysis)}: {_facts_words(held.facts)} → {_facts_words(facts)}",
        before=held.facts.model_dump(),
        after=facts.model_dump(),
        metadata={"analysis": analysis},
    )


def _package_facts(manifest: PackageManifest) -> PregnancyFacts:
    stated = manifest.pregnancy_facts
    return _NOT_STATED if stated is None else PregnancyFacts.model_validate(stated.model_dump())


def _not_taken(held: _Held, stated: PregnancyFacts) -> str | None:
    """What an import of a package that states ``stated`` says of an analyst's facts it keeps."""
    return _NOT_TAKEN if held.set_by_analyst and held.facts != stated else None


async def take_package_pregnancy(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    manifest: PackageManifest,
    user: CurrentUser,
) -> str | None:
    """Give the NIPT a package was imported for the facts the package states, unless an analyst
    saved them, and commit. Answers what the import says of facts it did not take
    (``package_facts_not_taken``)."""
    if manifest.pregnancy is None:
        return None
    await lock_clinical_audit_chain(session, family_identifier)
    held = await _held(session, family_identifier, manifest.analysis_key)
    stated = _package_facts(manifest)
    if not held.set_by_analyst:
        await _set_facts(
            session,
            family_uuid=family_uuid,
            family_identifier=family_identifier,
            analysis=manifest.analysis_key,
            held=held,
            facts=stated,
            set_by_analyst=False,
            user=user,
        )
    await session.commit()
    return _not_taken(held, stated)


async def package_facts_not_taken(
    session: AsyncSession, *, family_identifier: str, manifest: PackageManifest
) -> str | None:
    """What a delivery's check says when an analyst saved facts for the package's NIPT and the
    package states others, or none: they can be of another blood sample. None when an import takes
    the package's."""
    if manifest.pregnancy is None:
        return None
    return _not_taken(await _held(session, family_identifier, manifest.analysis_key), _package_facts(manifest))


async def analysis_pregnancy(
    session: AsyncSession, context: FamilyMetadataContext, analysis: str
) -> PregnancyOut:
    """The pregnancy of the family's NIPT ``analysis``: its facts, its fetuses and what they mean
    for the test. The NIPT pages, the reports and the signed record read it here."""
    facts = (await _held(session, context.family_id, analysis)).facts
    fetuses = analysis_fetuses(context.family_metadata, context.sample_rows, analysis)
    population, statement = population_statement(analysis_type_of(analysis), facts=facts, fetuses=len(fetuses))
    return PregnancyOut(
        analysis=analysis, fetuses=list(fetuses), facts=facts, population=population, statement=statement
    )


async def _nipt_context(
    session: AsyncSession, *, family_id: str, analysis: str, user: CurrentUser
) -> tuple[FamilyMetadataContext, str]:
    """The family as ``user`` may read it, and the key of its NIPT ``analysis`` names; refused when
    the family does not hold it, or it is no NIPT."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, analysis=analysis
    )
    key = context.scope.analysis
    if key is None or pregnancy_of(key) is None:
        raise AnalysisNotNamed("This analysis is not of a pregnancy.")
    return context, key


async def get_analysis_pregnancy(
    session: AsyncSession, *, family_id: str, analysis: str, user: CurrentUser
) -> PregnancyOut:
    """The pregnancy of one of the family's NIPTs, which ``analysis`` names."""
    context, key = await _nipt_context(session, family_id=family_id, analysis=analysis, user=user)
    return await analysis_pregnancy(session, context, key)


async def update_pregnancy_facts_for_user(
    session: AsyncSession, *, family_id: str, update: PregnancyFactsUpdate, user: CurrentUser
) -> PregnancyOut:
    """Save the facts of one of the family's NIPTs as an analyst's, and answer the pregnancy with
    them. Refused (409) when the facts it was made from are no longer the analysis's."""
    context, key = await _nipt_context(session, family_id=family_id, analysis=update.analysis, user=user)
    await lock_clinical_audit_chain(session, context.family_id)
    held = await _held(session, context.family_id, key)
    if held.facts != update.replaces:
        raise HTTPException(status_code=409, detail=PREGNANCY_CHANGED)
    await _set_facts(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        analysis=key,
        held=held,
        facts=update.facts,
        set_by_analyst=True,
        user=user,
    )
    await session.commit()
    return await analysis_pregnancy(session, context, key)
