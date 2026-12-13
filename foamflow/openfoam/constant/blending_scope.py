# -*- coding: utf-8 -*-
"""FF-0065. What the blending permits, in one place, for every writer that
files an interfacial model under a key.

v13 does not read an interfacial model because it is there. It reads the KEY
the model is filed under, asks the blending whether that key is meaningful, and
drops the model with a `FOAM Warning` when it is not
(`BlendedInterfacialModel<ModelType>::check()`):

    A dragModel was provided for air_dispersedIn_waterLiquid but the
    associated blending does not permit waterLiquid to be continuous so this
    model will not be used

The case still runs. The model the user chose is in the dictionary and is not
applied, and nothing but the log says so -- which is why the entry is P0 under
the register's "silently loses a user's input" rule.

Before this module the constraint lived in one branch of one writer
(`momentum_transfer._add_segregated_drag`, which deletes `_dispersedIn_` keys
when the blending model is `segregated`) and that branch only ran when the
SEPARATE `dragBlending` control was also `segregated`. Lift, virtual mass,
turbulent dispersion, wall lubrication and the whole of `heat_transfer.py` had
no such reasoning at all.

Two things live here:

* `effective_blending` -- the blending sections the case will actually carry.
  `PhasePropertiesEuler._build_blending` delegates to it, so the sections the
  predicate reasons about are by construction the sections that get written.
  There is no second derivation to drift.

* `BlendingScope` -- v13's three blending methods as predicates over those
  sections, ported from the pinned Foundation build (13-58ed5c2046ef,
  `applications/modules/multiphaseEuler/phaseSystem/interfacialModels/
  BlendedInterfacialModel/blendingMethods/`).

An unrecognised blending type, or a case that overrides `phaseProperties`
wholesale, permits EVERYTHING. The purpose of this module is to refuse what v13
is known to discard, never to refuse what it has not been shown to.
"""

# OpenFOAM's `rootSmall` for double precision: sqrt(small), small = 1e-15.
ROOT_SMALL = 1e-15 ** 0.5


def _value(db, xpath: str, default: str) -> str:
    return db.getValue(xpath) if db.exists(xpath) else default


def _number(value: str):
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def blending_xpath(rname: str) -> str:
    from foamflow.coredb.region_db import RegionDB
    return (RegionDB.getXPath(rname)
            + '/phaseInteractions/interactionModels/eulerEuler/blending')


def effective_blending(db, rname: str, phase_names: list, primary: str,
                       has_granular: bool, stationary) -> dict:
    """The `blending` sub-dictionary the case will carry.

    Moved here verbatim from `PhasePropertiesEuler._build_blending`, which now
    delegates to it. `stationary` is a predicate on a phase name, because a
    stationary phase is authored on the interaction pair and the two callers
    reach it differently.
    """
    base = blending_xpath(rname)
    full = _number(_value(db, base + '/minFullyContinuousAlpha', '0.7'))
    partial = _number(_value(db, base + '/minPartlyContinuousAlpha', '0.3'))
    model = _value(db, base + '/model', 'linear')
    # A granular (gas-solid) system defaults to a single continuous phase.
    # FF-0086: only an UNCHOSEN `linear` seed takes that default; the
    # Multiphase dialog records `modelChosen` when the user sets the model.
    chosen = _value(db, base + '/modelChosen', '').strip() == 'true'
    if model == 'linear' and has_granular and not chosen:
        model = 'continuous'

    # The 'continuous' model names the single continuous (reference) phase
    # instead of per-phase alpha thresholds.
    if model == 'continuous':
        return _withHeatSection(db, rname, phase_names, stationary, {
            'default': {
                'type': 'continuous',
                'phase': primary,
            }
        })

    # The 'segregated' model is a threshold-free blending (mutually-segregating
    # free-surface multi-fluid, e.g. damBreak4phase: blending default { type
    # segregated; }).
    if model == 'segregated':
        return _withHeatSection(db, rname, phase_names, stationary,
                                {'default': {'type': 'segregated'}})

    # A stationary (fixed-bed) phase never becomes continuous — its blending
    # thresholds are `none` (bed tutorial: minFullyContinuousAlpha.solid none).
    def _coeffs(full_v, partial_v):
        out = {}
        for name in phase_names:
            if stationary(name):
                out[f'minFullyContinuousAlpha.{name}'] = 'none'
                out[f'minPartlyContinuousAlpha.{name}'] = 'none'
            else:
                # Optional per-phase thresholds (boilingBed gas 0.7/0.5,
                # liquid 0.5/0.3) override the uniform values, authored as
                # `blendingFull.<phase>` / `blendingPartial.<phase>`.
                pf = _value(db, base + f'/blendingFull.{name}', '').strip()
                pp = _value(db, base + f'/blendingPartial.{name}', '').strip()
                out[f'minFullyContinuousAlpha.{name}'] = _number(pf) if pf else full_v
                out[f'minPartlyContinuousAlpha.{name}'] = _number(pp) if pp else partial_v
        if model == 'hyperbolic':
            # MOD-022: hyperbolic.C:70-76 reads minContinuousAlpha.<phase>
            # (per phase; the Full Alpha value) and transitionAlphaScale.
            # There is no minPartlyContinuousAlpha. The scale has no v13
            # default; 0.2 is the authored starting value of the dialog.
            out = {k.replace('minFullyContinuousAlpha', 'minContinuousAlpha'): v
                   for k, v in out.items() if k.startswith('minFully')}
            out['transitionAlphaScale'] = _number(_value(
                db, base + '/hyperbolicTransitionScale', '0.2'))
        return out

    result = {
        'default': {
            'type': model,
            **_coeffs(full, partial),
        }
    }

    # Optional second blending section: a named group with its own thresholds.
    # Named 'segregated' by default (bubbleColumn, aeratedStirredTank), but a
    # heat/mass-transfer case uses the matching selector name, e.g.
    # 'heatAndDiffusiveMassTransfer' (bubbleColumnEvaporating, thresholds 0/1).
    # Emitted only when authored, so single-section cases are unaffected.
    seg_partial = _value(db, base + '/segregatedMinPartlyContinuousAlpha', '').strip() or ('0.5' if _value(db, base.rsplit('/', 1)[0] + '/dragBlending', 'none') == 'segregated' else '')  # FA-A18-1: the drag names this section, read with no fallback (generateBlendedInterfacialModels.H:58-60)
    if seg_partial:
        seg_name = _value(db, base + '/segregatedName', 'segregated')
        seg_full = _number(_value(db, base + '/segregatedMinFullyContinuousAlpha', str(full)))
        seg_partial_n = _number(seg_partial)
        result[seg_name] = {'type': model, **_coeffs(seg_full, seg_partial_n)}

    return _withHeatSection(db, rname, phase_names, stationary, result)


def _withHeatSection(db, rname, phase_names, stationary, result):
    """FA-RC2-2: heatTransfer `blending <name>;` names a section of this
    dictionary (v13 generateBlendedInterfacialModels.H:58-60 looks it up).
    A heat blending other than none/default/linear (inline) gets its section
    when none was authored, with the tutorial thresholds
    (bubbleColumnEvaporating: linear, partly 0, fully 1)."""
    from foamflow.coredb.region_db import RegionDB
    name = _value(db, RegionDB.getXPath(rname)
                  + '/phaseInteractions/interactionModels/eulerEuler/heatBlending',
                  'none').strip()
    if name in ('', 'none', 'default', 'linear') or name in result:
        return result
    section = {'type': 'linear'}
    for phase in phase_names:
        if stationary(phase):
            section[f'minPartlyContinuousAlpha.{phase}'] = 'none'
            section[f'minFullyContinuousAlpha.{phase}'] = 'none'
        else:
            section[f'minPartlyContinuousAlpha.{phase}'] = 0
            section[f'minFullyContinuousAlpha.{phase}'] = 1
    result[name] = section
    return result


class BlendingScope:
    """v13's blending methods as predicates over the emitted sections.

    `canBeContinuous` and `canSegregate` are the two questions
    `BlendedInterfacialModel::check()` asks, and the two this class answers.
    Anything it does not recognise it permits.
    """

    def __init__(self, sections: dict, unconstrained: bool = False):
        self._sections = sections or {}
        self._unconstrained = bool(unconstrained)

    # ------------------------------------------------------------------ build

    @classmethod
    def forRegion(cls, db, rname: str, phase_names: list, primary: str,
                  has_granular: bool, stationary) -> 'BlendingScope':
        from foamflow.coredb.region_db import RegionDB
        raw = _value(
            db,
            RegionDB.getXPath(rname)
            + '/phaseInteractions/interactionModels/eulerEuler/rawPhaseProperties',
            '')
        if raw and raw.strip():
            # The case replaces phaseProperties wholesale, so the sections this
            # module would compute are not the sections v13 will read. Nothing
            # can be refused on evidence that does not apply.
            return cls({}, unconstrained=True)
        return cls(effective_blending(
            db, rname, phase_names, primary, has_granular, stationary))

    # ------------------------------------------------------------- inspection

    @property
    def sections(self) -> dict:
        return self._sections

    def has(self, section: str) -> bool:
        return section in self._sections

    def typeOf(self, section: str) -> str:
        sec = self._sections.get(section) or self._sections.get('default') or {}
        return sec.get('type', '')

    # ------------------------------------------------------------- predicates

    def canBeContinuous(self, phase: str, section: str = 'default') -> bool:
        """`blendingMethod::canBeContinuous(index)`, by phase name.

        continuous -- true only for the phase the section names, and v13 also
                      requires that phase to be IN the interface, which the
                      caller guarantees by passing one of the pair.
        segregated -- false for every phase.
        linear     -- true when that phase's minFullyContinuousAlpha is valid,
                      i.e. authored and not `none` (the stationary fixed-bed
                      spelling).
        """
        if self._unconstrained:
            return True
        sec = self._sections.get(section) or self._sections.get('default')
        if not sec:
            return True
        kind = sec.get('type', '')
        if kind == 'continuous':
            return phase == sec.get('phase')
        if kind == 'segregated':
            return False
        if kind == 'linear':
            return _valid(sec.get(f'minFullyContinuousAlpha.{phase}'))
        if kind == 'hyperbolic':
            # hyperbolic.C:83-85: canBeContinuous is minContinuousAlpha.valid.
            return _valid(sec.get(f'minContinuousAlpha.{phase}'))
        return True

    def canSegregate(self, a: str, b: str, section: str = 'default') -> bool:
        """`blendingMethod::canSegregate()`, for the interface {a, b}.

        `linear::canSegregate` is the cross-sum test, and it is the whole of
        shape A of this entry: two thresholds that add to exactly 1 are not
        `> 1 + rootSmall`, so the profile named `segregated` segregates nothing
        and the drag filed under `<a>_segregatedWith_<b>` is dropped.
        """
        if self._unconstrained:
            return True
        sec = self._sections.get(section) or self._sections.get('default')
        if not sec:
            return True
        kind = sec.get('type', '')
        if kind == 'segregated':
            return True
        if kind == 'continuous':
            return False
        if kind == 'linear':
            if not (self.canBeContinuous(a, section)
                    and self.canBeContinuous(b, section)):
                return False
            fa = sec.get(f'minFullyContinuousAlpha.{a}')
            fb = sec.get(f'minFullyContinuousAlpha.{b}')
            pa = sec.get(f'minPartlyContinuousAlpha.{a}')
            pb = sec.get(f'minPartlyContinuousAlpha.{b}')
            if not all(isinstance(v, (int, float)) for v in (fa, fb, pa, pb)):
                return True
            return (fa + pb > 1 + ROOT_SMALL) or (fb + pa > 1 + ROOT_SMALL)
        if kind == 'hyperbolic':
            # hyperbolic.C:89-95: both can be continuous and the minima sum
            # to more than one.
            if not (self.canBeContinuous(a, section)
                    and self.canBeContinuous(b, section)):
                return False
            ma = sec.get(f'minContinuousAlpha.{a}')
            mb = sec.get(f'minContinuousAlpha.{b}')
            if not all(isinstance(v, (int, float)) for v in (ma, mb)):
                return True
            return ma + mb > 1 + ROOT_SMALL
        return True

    # ---------------------------------------------------------------- refusal

    def refuseDispersed(self, concept: str, dispersed: str, continuous: str,
                        section: str = 'default'):
        """Raise unless v13 would use `<dispersed>_dispersedIn_<continuous>`.

        Writing the key anyway is the silent-loss half of this defect: the
        dictionary reads exactly as the user authored it and the solver ignores
        the entry. Substituting a different key here would change the physics
        just as silently, so the case is not written.
        """
        if self.canBeContinuous(continuous, section):
            return
        raise ValueError(
            f"The {concept} model on {dispersed}/{continuous} is filed under "
            f"'{dispersed}_dispersedIn_{continuous}', and the blending this "
            f"case generates ({self.typeOf(section) or 'unset'}) does not "
            f"permit {continuous} to be continuous. OpenFOAM v13 would read "
            f"the entry, warn once in the log and run WITHOUT that model. "
            f"Change Blending model on Setup > Models > Multiphase, or remove "
            f"the {concept} model from that phase pair. The case is not "
            f"written, because substituting another key here would change the "
            f"physics silently.")

    def refuseSegregated(self, concept: str, a: str, b: str,
                         section: str = 'default'):
        """Raise unless v13 would use `<a>_segregatedWith_<b>`."""
        if self.canSegregate(a, b, section):
            return
        sec = self._sections.get(section) or {}
        detail = ''
        if self.typeOf(section) == 'linear':
            fa = sec.get(f'minFullyContinuousAlpha.{a}')
            fb = sec.get(f'minFullyContinuousAlpha.{b}')
            pa = sec.get(f'minPartlyContinuousAlpha.{a}')
            pb = sec.get(f'minPartlyContinuousAlpha.{b}')
            if all(isinstance(v, (int, float)) for v in (fa, fb, pa, pb)):
                detail = (
                    f" linear blending segregates only where a cross-sum "
                    f"exceeds 1: {fa} + {pb} = {fa + pb} and {fb} + {pa} = "
                    f"{fb + pa}, and neither is greater than 1. Raise the "
                    f"partly-continuous threshold of the '{section}' section "
                    f"(v13's aeratedStirredTankMRF uses 0.3 in default and "
                    f"0.5 in segregated, which gives 1.2).")
        raise ValueError(
            f"The {concept} model on {a}/{b} is filed under "
            f"'{a}_segregatedWith_{b}' against the '{section}' blending "
            f"section, and that section does not permit segregation."
            + detail +
            f" OpenFOAM v13 would read the entry, warn once in the log and run "
            f"WITHOUT that model. Set Drag blending back to 'none' on "
            f"Setup > Models > Multiphase, or give the blending thresholds "
            f"that can segregate. The case is not written, because "
            f"substituting another key here would change the physics silently.")


def _valid(threshold) -> bool:
    """`Foam::dimensionedScalar::valid` on a blending threshold: a number is
    valid, the `none` a stationary phase carries is not."""
    if threshold is None:
        return False
    if isinstance(threshold, str):
        return threshold.strip().lower() != 'none'
    return True


def stationary_predicate(pair_options: dict, solid_names=()):
    """A phase flagged stationary (fixed-bed packed solid) on its interaction
    pair. The same rule `PhasePropertiesEuler._is_stationary` applies, in a form
    the writers that have no such method can use."""
    def _is_stationary(phase_name: str) -> bool:
        # GG-310 follow-up: solid-material phases (solid_phase_names).
        if phase_name in (solid_names or ()):
            return True
        for (_cont, disp), opts in (pair_options or {}).items():
            if (disp == phase_name
                    and (opts.get('stationaryPhase') or '').strip().lower() == 'true'):
                return True
        return False
    return _is_stationary


# ------------------------------------------------------------ FF-0791
# Appended so no cited line moves (FF-H712). Owner decision 2026-11-30 (option B): a
# stored `linear` blending that carries AUTHORED content counts as chosen and survives a
# granular phase, exactly as one with `modelChosen` does. Authored content is a second
# section (segregatedMinPartlyContinuousAlpha set: aeratedStirredTankMRF `segregated`,
# bubbleColumnEvaporating `heatAndDiffusiveMassTransfer`), thresholds other than the seed
# 0.7 / 0.3 (uniform or per phase), or Drag blending `segregated`. Only an untouched
# linear seed still takes FF-0086's kinetic-theory default `continuous`. v13 puts no
# constraint on the blending type for a granular phase (kineticTheoryModel.C:37-62 needs
# only the continuous phase, :459 the drag on that interface).

SEED_FULL, SEED_PARTIAL = 0.7, 0.3


def _differs(text: str, seed: float) -> bool:
    text = (text or '').strip()
    if not text:
        return False
    try:
        return abs(float(text) - seed) > 1e-12
    except ValueError:
        return True      # a batch parameter ($name) or any non-number is the user's


def blending_authored(db, rname: str) -> bool:
    """True when the stored blending carries content the user authored beyond the seed."""
    base = blending_xpath(rname)
    if _value(db, base + '/segregatedMinPartlyContinuousAlpha', '').strip():
        return True
    if _value(db, base.rsplit('/', 1)[0] + '/dragBlending', 'none').strip() == 'segregated':
        return True
    if (_differs(_value(db, base + '/minFullyContinuousAlpha', ''), SEED_FULL)
            or _differs(_value(db, base + '/minPartlyContinuousAlpha', ''), SEED_PARTIAL)):
        return True
    try:
        children = db.getElements(base + '/*') or []
    except Exception:  # noqa: BLE001 - no blending element
        children = []
    for el in children:
        tag = el.tag.rsplit('}', 1)[-1]
        if tag.startswith(('blendingFull.', 'blendingPartial.')) and (el.text or '').strip():
            return True
    return False


def granular_default_applies(db, rname: str, has_granular: bool) -> bool:
    """True when FF-0086's granular default turns the stored blending into `continuous`:
    a granular phase, an unchosen `linear`, and no authored content."""
    if not has_granular:
        return False
    base = blending_xpath(rname)
    if _value(db, base + '/model', 'linear') != 'linear':
        return False
    if _value(db, base + '/modelChosen', '').strip() == 'true':
        return False
    return not blending_authored(db, rname)


_effective_blending_before_ff0791 = effective_blending


def effective_blending(db, rname: str, phase_names: list, primary: str,  # noqa: F811
                       has_granular: bool, stationary) -> dict:
    """FF-0791: as before, except that an authored linear blending is not replaced by the
    granular default (has_granular only feeds that replacement)."""
    if has_granular and not granular_default_applies(db, rname, has_granular):
        has_granular = False
    return _effective_blending_before_ff0791(db, rname, phase_names, primary, has_granular, stationary)


_forRegion_before_ff0791 = BlendingScope.forRegion.__func__


def _forRegion_ff0791(cls, db, rname, phase_names, primary, has_granular, stationary):
    scope = _forRegion_before_ff0791(cls, db, rname, phase_names, primary, has_granular, stationary)
    scope._granularDefault = (not scope._unconstrained
                              and granular_default_applies(db, rname, has_granular))
    return scope


BlendingScope.forRegion = classmethod(_forRegion_ff0791)

GRANULAR_DEFAULT_TEXT = (
    "The {concept} model on {a}/{b} is filed under '{key}', but this case's blending is "
    "'continuous' ({primary} continuous): the region has a granular phase, and a Linear blending "
    "left as the untouched default becomes Continuous there (the kinetic-theory default). "
    "Continuous blending {what}, so OpenFOAM v13 would read the entry, warn once in the log and "
    "run WITHOUT that model. To keep it, choose the Blending model explicitly on Setup > Models > "
    "Multiphase (for example Linear, and give it the thresholds or the second section the {concept} "
    "needs), or remove the {concept} model from that phase pair. The case is not written, because "
    "substituting another key here would change the physics silently.")

_refuseDispersed_before_ff0791 = BlendingScope.refuseDispersed
_refuseSegregated_before_ff0791 = BlendingScope.refuseSegregated


def _refuseDispersed_ff0791(self, concept, dispersed, continuous, section='default'):
    if getattr(self, '_granularDefault', False) and not self.canBeContinuous(continuous, section):
        primary = (self._sections.get('default') or {}).get('phase', '')
        raise ValueError(GRANULAR_DEFAULT_TEXT.format(
            concept=concept, a=dispersed, b=continuous, key=f'{dispersed}_dispersedIn_{continuous}',
            primary=primary, what=f'does not permit {continuous} to be continuous'))
    return _refuseDispersed_before_ff0791(self, concept, dispersed, continuous, section)


def _refuseSegregated_ff0791(self, concept, a, b, section='default'):
    if getattr(self, '_granularDefault', False) and not self.canSegregate(a, b, section):
        primary = (self._sections.get('default') or {}).get('phase', '')
        raise ValueError(GRANULAR_DEFAULT_TEXT.format(
            concept=concept, a=a, b=b, key=f'{a}_segregatedWith_{b}', primary=primary,
            what='never segregates'))
    return _refuseSegregated_before_ff0791(self, concept, a, b, section)


BlendingScope.refuseDispersed = _refuseDispersed_ff0791
BlendingScope.refuseSegregated = _refuseSegregated_ff0791
