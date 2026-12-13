# -*- coding: utf-8 -*-
"""Optional per-material thermo leaves for the physicalProperties writers (wave 5, GTHM).

Every leaf lives under ``<material>/thermoType`` and is optional; a material that
carries none of them writes exactly what it wrote before. Kept out of
thermophysical_properties.py so adding them moves none of that file's cited lines.

Scan ids: MA-002 (dpdt), MOD-014 / MOD-015 / MA-007 (constSolidThermo,
constAnisoSolidThermo, zonal / file properties), MA-003 (reacting icoPolynomial
guard), MA-008 (liquidProperties overrides), MA-009 (premixed Xi coefficients).
"""

SOLID_MODELS = ('heSolidThermo', 'constSolidThermo', 'constAnisoSolidThermo')
PROPERTY_TYPES = ('uniform', 'zonal', 'file')


def _leaf(db, path, name):
    """Stripped text of ``<material>/thermoType/<name>``, '' when absent."""
    xp = f'{path}/thermoType/{name}'
    try:
        return (db.getValue(xp) or '').strip() if db.exists(xp) else ''
    except (LookupError, TypeError, ValueError):
        return ''


def _materialName(db, path):
    try:
        return db.getValue(path + '/name') or path
    except (LookupError, TypeError, ValueError):
        return path


def dpdtEntry(db, path):
    """MA-002: ``{'dpdt': 'false'}`` when the dp/dt term is switched off.

    basicThermo.C:279 reads ``dpdt`` with lookupOrDefault<Switch>("dpdt", true), so
    only the non-default value is written and every existing case is unchanged.
    """
    return {'dpdt': 'false'} if _leaf(db, path, 'dpdt').lower() in ('false', 'no', 'off', '0') else {}


def solidModel(db, path):
    """The solid thermo model stored on the material, heSolidThermo when none."""
    model = _leaf(db, path, 'solidModel')
    return model if model in SOLID_MODELS else 'heSolidThermo'


def _zones(text):
    """``"zoneA 380; zoneB 200"`` -> {'zoneA': '380', 'zoneB': '200'}."""
    zones = {}
    for entry in text.split(';'):
        parts = entry.split(None, 1)
        if len(parts) == 2:
            zones[parts[0]] = parts[1].strip()
    return zones


def _property(db, path, name, value):
    """constSolidThermoTemplates.C:30-120: one ``uniform | zonal | file`` property."""
    kind = _leaf(db, path, name + 'Type') or 'uniform'
    if kind == 'file':
        return {'type': 'file'}
    block = {'type': kind, 'value': value}
    if kind == 'zonal':
        zones = _zones(_leaf(db, path, name + 'Zones'))
        if not zones:
            raise ValueError(
                f"The solid property '{name}' is set to zonal but lists no zones. "
                f"Enter the zones as 'zoneName value; ...' in the material's dialog.")
        block['zones'] = zones
    return block


def constSolidThermoDict(db, path, density, specificHeat, transport):
    """MOD-014 / MOD-015 / MA-007: the ``constSolidThermo`` family, or None.

    constSolidThermo.C:42-60 reads rho, Cv and kappa (each a sub-dictionary with
    a ``type``); constAnisoSolidThermo.C:42-46 reads Kappa as a vector instead of
    kappa. Returns None for the default heSolidThermo so the caller's own
    construction runs untouched.
    """
    model = solidModel(db, path)
    if model == 'heSolidThermo':
        return None
    from foamflow.base.material.material import (
        DensitySpecification, SpecificHeatSpecification, TransportSpecification)
    name = _materialName(db, path)
    if density != DensitySpecification.CONSTANT \
            or specificHeat != SpecificHeatSpecification.CONSTANT \
            or transport != TransportSpecification.CONSTANT:
        raise ValueError(
            f"Material '{name}' uses {model}, which takes constant density, specific heat "
            f"and thermal conductivity only. Set those three to Constant, or choose the "
            f"heSolidThermo model.")
    data = {
        'thermoType': model,
        'rho': _property(db, path, 'rho', db.getValue(path + '/density/constant')),
        'Cv': _property(db, path, 'Cv', db.getValue(path + '/specificHeat/constant')),
    }
    if model == 'constAnisoSolidThermo':
        components = _leaf(db, path, 'Kappa').replace('(', ' ').replace(')', ' ').split()
        if len(components) != 3:
            raise ValueError(
                f"Material '{name}' uses constAnisoSolidThermo but its Kappa is not three "
                f"conductivity components. Enter 'kx ky kz' in the material's dialog.")
        data['Kappa'] = _property(db, path, 'kappa', '(' + ' '.join(components) + ')')
    else:
        data['kappa'] = _property(db, path, 'kappa',
                                  db.getValue(path + '/transport/thermalConductivity'))
    return data


def isReactingChemistry():
    """True when finite-rate chemistry is switched on for the case."""
    try:
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        from foamflow.openfoam.v13.combustion_registry import CHEMISTRY_WORKFLOWS
        if SpeciesCombustionModelDB.getWorkflowType() not in CHEMISTRY_WORKFLOWS:
            return False
        return bool(SpeciesCombustionModelDB.getChemistryParams().get('enabled', False))
    except Exception as exc:  # noqa: BLE001 - a case without the species models is not reacting
        writer_fault('material_extras.isReactingChemistry', exc); return False


def refuseReactingIcoPolynomial(data, db, mid):
    """MA-003: a reacting mixture over icoPolynomial cannot be built by v13.

    icoPolynomial refuses coefficient mixing (icoPolynomialI.H:196,216,243), so a
    polynomial-density MIXTURE is written under valueMulticomponentMixture. The
    chemistry model is then compiled on demand for that combination and the
    compile fails (FOAM FATAL IO ERROR: Failed wmake
    dynamicCode/EulerImplicit_chemistryModel_..._icoPolynomial_...; the
    counterFlowFlame2D probe, scratch_w3p1/compile_probe/sweep_part2.log:34).
    The writer refuses it up front rather than producing a case that dies in the
    solver; non-reacting mixtures over icoPolynomial still run (hotRoom probes).
    """
    thermo = data.get('thermoType') if isinstance(data, dict) else None
    if not isinstance(thermo, dict) or thermo.get('equationOfState') != 'icoPolynomial':
        return
    if thermo.get('mixture') in (None, 'pureMixture') or not isReactingChemistry():
        return
    from foamflow.coredb.material_db import MaterialDB
    raise ValueError(
        f"Material '{MaterialDB.getName(mid)}' is a mixture with a Polynomial density "
        f"(icoPolynomial) and finite-rate chemistry is on. OpenFOAM v13 cannot build "
        f"the chemistry model for that combination (icoPolynomial does not support "
        f"coefficient mixing). Use Constant, Perfect Gas or another density "
        f"specification for the mixture, or switch chemistry off.")


#: GAP-V02-17..19: the solidProperties classes OpenFOAM 13 builds by name
#: (solidProperties/C/C.C:34-35, CaCO3/CaCO3.C, ash/ash.C).
BUILTIN_SOLID_CLASSES = ('C', 'CaCO3', 'ash')


def builtinSolidClass(db, path):
    """The built-in class chosen for a cloud solid, None for typed coefficients.

    solidMixtureProperties.C:40-53: a ``solids`` entry that is not a dictionary is
    taken as the class name (solidProperties::New(word)), so the component is
    written as the bare keyword and named by the class in the cloud as well.
    """
    cls = _leaf(db, path, 'solidPropertiesClass')
    return cls if cls in BUILTIN_SOLID_CLASSES else None


#: liquidProperties.C:145-157 readIfPresent keys (the built-in class constants).
LIQUID_OVERRIDE_KEYS = ('Tc', 'Pc', 'Vc', 'Zc', 'Tt', 'Pt', 'Tb', 'dipm', 'omega', 'delta')


def liquidOverrides(db, path):
    """MA-008: coefficient overrides for a built-in liquid, {} when none.

    thermophysicalPropertiesSelector.C:48-60 hands `mixture { H2O { ... } }` to
    liquidProperties::New(dict) (type = the sub-dictionary's name), and
    liquidProperties::readIfPresent (liquidProperties.C:145-157) takes any of
    LIQUID_OVERRIDE_KEYS from it. The leaf holds "Tc 650 omega 0.34" pairs.
    """
    tokens = _leaf(db, path, 'liquidOverrides').split()
    if len(tokens) % 2:
        raise ValueError(
            f"Material '{_materialName(db, path)}': the liquid property overrides must be "
            f"'name value' pairs, e.g. Tc 650 omega 0.34.")
    out = {}
    for key, value in zip(tokens[0::2], tokens[1::2]):
        if key not in LIQUID_OVERRIDE_KEYS:
            raise ValueError(
                f"Material '{_materialName(db, path)}': '{key}' is not a liquid property "
                f"v13 can override. Use one of {', '.join(LIQUID_OVERRIDE_KEYS)}.")
        out[key] = value
    return out


def standardEntropy(db, path, default=0):
    """MA-009: Sf of the polynomial thermo models (hPolynomial / ePolynomial read Sf).

    Optional ``<material>/standardStateEntropy``; absent = the 0 the writer always wrote.
    """
    xp = path + '/standardStateEntropy'
    try:
        raw = (db.getValue(xp) or '').strip() if db.exists(xp) else ''
    except (LookupError, TypeError, ValueError):
        raw = ''
    return raw or default


#: forSolids.H:46-58 beyond the defaults: constAnisoSolid / exponentialSolid
#: transport, ePower / eIcoTabulated thermo (rhoConst only, all internal energy).
SOLID_TRANSPORT_VARIANTS = ('constAnisoSolid', 'exponentialSolid')
SOLID_THERMO_VARIANTS = ('ePower', 'eIcoTabulated')


def _pairs(db, path, name, required):
    text = _leaf(db, path, name).split()
    if len(text) % 2:
        raise ValueError(
            f"Material '{_materialName(db, path)}': the entry '{name}' must be 'name value' pairs.")
    pairs = dict(zip(text[0::2], text[1::2]))
    missing = [k for k in required if k not in pairs]
    if missing:
        raise ValueError(
            f"Material '{_materialName(db, path)}': '{name}' needs {', '.join(required)} "
            f"(missing {', '.join(missing)}).")
    return pairs


def applySolidVariants(db, path, thermo, mix):
    """MOD-016: the extra heSolidThermo transport / thermo types of forSolids.H.

    constAnisoSolidTransport.C:39 reads a vector `kappa`; exponentialSolidTransport.C:44-46
    reads kappa0, n0, Tref; ePowerThermo.C reads C0, n0, Tref and hf;
    eIcoTabulatedThermo.C:36-52 reads hf, sf and a Cv Function1. Absent leaves change nothing.
    """
    transport = _leaf(db, path, 'solidTransport')
    if transport == 'constAnisoSolid':
        components = _leaf(db, path, 'Kappa').replace('(', ' ').replace(')', ' ').split()
        if len(components) != 3:
            raise ValueError(
                f"Material '{_materialName(db, path)}' uses constAnisoSolid transport but its "
                f"Kappa is not three components. Enter 'kx ky kz'.")
        thermo['transport'] = transport
        mix['transport'] = {'kappa': '(' + ' '.join(components) + ')'}
    elif transport == 'exponentialSolid':
        pairs = _pairs(db, path, 'solidTransportCoeffs', ('kappa0', 'n0', 'Tref'))
        thermo['transport'] = transport
        mix['transport'] = {k: pairs[k] for k in ('kappa0', 'n0', 'Tref')}
    thermoModel = _leaf(db, path, 'solidThermoModel')
    hf = mix.get('thermodynamics', {}).get('hf', '0')
    if thermoModel == 'ePower':
        pairs = _pairs(db, path, 'solidThermoCoeffs', ('C0', 'n0', 'Tref'))
        thermo['thermo'] = thermoModel
        mix['thermodynamics'] = {'hf': hf, **{k: pairs[k] for k in ('C0', 'n0', 'Tref')}}
    elif thermoModel == 'eIcoTabulated':
        table = _leaf(db, path, 'solidThermoCoeffs').split()
        if len(table) < 4 or len(table) % 2:
            raise ValueError(
                f"Material '{_materialName(db, path)}': eIcoTabulated needs a Cv table of "
                f"'temperature value' pairs (at least two rows).")
        thermo['thermo'] = thermoModel
        mix['thermodynamics'] = {
            'hf': hf, 'sf': 0,
            'Cv': {'type': 'table',
                   'values': '(' + ' '.join(f'({t} {v})' for t, v in zip(table[0::2], table[1::2])) + ')'}}


# ---------------------------------------------------------------------------
# MOD-017 / MOD-018 / MA-010: extra fluid EOS, tabulated and transport models
# ---------------------------------------------------------------------------
import re as _re; from foamflow.openfoam.generation_report import writer_fault

#: adiabaticPerfectFluid.C:39-42 reads p0, rho0, gamma, B from the equationOfState sub-dictionary.
ADIABATIC_COEFFS = ('p0', 'rho0', 'gamma', 'B')
#: forLiquids.H:44-60: adiabaticPerfectFluid exists only with constTransport and hConst / eConst.
EOS_VARIANTS = ('adiabaticPerfectFluid', 'icoTabulated', 'linear')
#: forTabulated.H:53-65: icoTabulated + hIcoTabulated | eIcoTabulated + icoTabulatedTransport.
TABULATED_LEAVES = (('tabRho', 'rho', 'equationOfState'), ('tabCp', None, 'thermodynamics'),
                    ('tabMu', 'mu', 'transport'), ('tabKappa', 'kappa', 'transport'))
#: AndradeTransport.H:123 (5-element muCoeffs / kappaCoeffs), WLFTransport.C:36-46,
#: logPolynomialTransport.C:36-50 (muLogCoeffs<8> / kappaLogCoeffs<8>). None of the three has a
#: static instantiation (no for*.H names them), so v13 compiles the combination on demand.
TRANSPORT_VARIANTS = ('Andrade', 'WLF', 'logPolynomial')


def _table(db, path, leaf, label):
    tokens = _leaf(db, path, leaf).split()
    if len(tokens) < 4 or len(tokens) % 2:
        raise ValueError(
            f"Material '{_materialName(db, path)}': the {label} table needs 'temperature value' "
            f"pairs (at least two rows).")
    return {'type': 'table',
            'values': '(' + ' '.join(f'({t} {v})' for t, v in zip(tokens[0::2], tokens[1::2])) + ')'}


def _named(db, path, leaf, scalars, lists):
    """Parse 'name value' scalars and 'name (v v ..)' lists of ``<thermoType>/<leaf>``."""
    text = _leaf(db, path, leaf)
    found = {name: [x for x in body.split()] for name, body in _re.findall(r'([\w<>]+)\s*\(([^)]*)\)', text)}
    rest = _re.sub(r'[\w<>]+\s*\([^)]*\)', ' ', text).split()
    plain = dict(zip(rest[0::2], rest[1::2]))
    out = {}
    for name in scalars:
        if name not in plain:
            raise ValueError(f"Material '{_materialName(db, path)}': '{leaf}' needs '{name} <value>'.")
        out[name] = plain[name]
    for name, size in lists:
        if len(found.get(name, [])) != size:
            raise ValueError(
                f"Material '{_materialName(db, path)}': '{leaf}' needs '{name} (<{size} values>)'.")
        out[name] = found[name]
    return out


def applyFluidVariants(data, db, path):
    """Apply the optional fluid EOS / transport leaves to a built physicalProperties dict.

    Returns the dict to write (a new one for icoTabulated). Absent leaves change nothing.
    """
    if not isinstance(data, dict) or not isinstance(data.get('thermoType'), dict):
        return data
    thermo, mix = data['thermoType'], data.get('mixture')
    eos, name = _leaf(db, path, 'eosVariant'), _materialName(db, path)
    if eos == 'adiabaticPerfectFluid':
        if (thermo.get('mixture') != 'pureMixture' or thermo.get('transport') != 'const'
                or thermo.get('thermo') not in ('hConst', 'eConst')):
            raise ValueError(
                f"Material '{name}': adiabaticPerfectFluid exists only for a pure fluid with constant "
                f"viscosity and constant specific heat (v13 forLiquids.H:44-60).")
        coeffs = _named(db, path, 'eosCoeffs', ADIABATIC_COEFFS, ())
        thermo['equationOfState'] = eos
        # AUD-014: adiabaticPerfectFluid is instantiated only through forLiquids
        # (rhoFluidThermos.C:41); psiThermos.C:38 is forGases only, so a
        # perfectGas-based hePsiThermo has no such entry in v13.
        thermo['type'] = 'heRhoThermo'
        mix['equationOfState'] = coeffs
    elif eos == 'icoTabulated':
        internal = thermo.get('energy') == 'sensibleInternalEnergy'
        specie = dict((mix or {}).get('specie') or {'molWeight': '28.96'})
        specie = {'molWeight': specie.get('molWeight', '28.96')}
        cpKey = 'Cv' if internal else 'Cp'
        hf = (mix or {}).get('thermodynamics', {}).get('Hf', (mix or {}).get('thermodynamics', {}).get('hf', 0))
        blocks = {'equationOfState': {}, 'thermodynamics': {'hf': hf, 'sf': 0}, 'transport': {}}
        # FF-0887 (owner decision 2026-12-02): with an Extra Transport Model the transport
        # block below is that model's (v13 compiles Andrade/WLF/logPolynomial with
        # hIcoTabulated/eIcoTabulated and icoTabulated on demand, etc/codeTemplates/
        # dynamicCode/fluidThermo:41-87), so the viscosity and conductivity tables are unused
        # and not demanded.
        ownTransport = _leaf(db, path, 'transportModel') in TRANSPORT_VARIANTS
        for leaf, key, block in TABULATED_LEAVES:
            if ownTransport and block == 'transport':
                continue
            blocks[block][key or cpKey] = _table(db, path, leaf, key or cpKey)
        thermo = {'type': 'heRhoThermo', 'mixture': 'pureMixture', 'transport': 'icoTabulated',
                  'thermo': 'eIcoTabulated' if internal else 'hIcoTabulated',
                  'equationOfState': 'icoTabulated', 'specie': 'specie',
                  'energy': 'sensibleInternalEnergy' if internal else 'sensibleEnthalpy'}
        data = {'thermoType': thermo, 'mixture': {'specie': specie, **blocks}}
        mix = data['mixture']
    variant = _leaf(db, path, 'transportModel')
    if variant:
        if variant not in TRANSPORT_VARIANTS:
            raise ValueError(f"Material '{name}': unknown transport model '{variant}'.")
        if isinstance(mix, dict) and thermo.get('mixture') == 'pureMixture':
            if variant == 'Andrade':
                tr = _named(db, path, 'transportCoeffs', (), (('muCoeffs', 5), ('kappaCoeffs', 5)))
            elif variant == 'WLF':
                tr = _named(db, path, 'transportCoeffs', ('mu0', 'Tr', 'C1', 'C2', 'Pr'), ())
            else:
                tr = _named(db, path, 'transportCoeffs', (), (('muLogCoeffs<8>', 8), ('kappaLogCoeffs<8>', 8)))
            thermo['transport'] = variant
            mix['transport'] = tr
    return data


# ---------------------------------------------------------------------------
# ml-wsolid (plan 06 section 6.3 / 6.4): solid TABLE specific heat and
# conductivity, and the solid janaf refusal. See foamflow/base/material/
# solid_tables.py for the v13 sources; forSolids.H:40-73 and the on-demand
# template etc/codeTemplates/dynamicCode/solidThermo:45-56 list the only solid
# thermos v13 can build: eConst, ePolynomial, ePower, eIcoTabulated.
# ---------------------------------------------------------------------------

#: SpecificHeatSpecification value -> heSolidThermo thermo word. janaf has none.
SOLID_THERMO_BY_SPEC = {'constant': 'eConst', 'polynomial': 'ePolynomial', 'table': 'eIcoTabulated'}


def _specValue(spec):
    return getattr(spec, 'value', spec)


def _solidJanafMessage(name):
    return (f"Material '{name}' is a solid with a JANAF specific heat. OpenFOAM v13 has no "
            f"JANAF thermo for solids (heSolidThermo takes eConst, ePolynomial, ePower or "
            f"eIcoTabulated only, and cannot compile another). Use Constant, Polynomial or "
            f"Table for the specific heat.")


def _thermoVariant(db, path):
    return _leaf(db, path, 'solidThermoModel') in SOLID_THERMO_VARIANTS


def _transportVariant(db, path):
    return _leaf(db, path, 'solidTransport') in SOLID_TRANSPORT_VARIANTS


def solidThermoName(db, path, specificHeatSpec):
    """The heSolidThermo ``thermo`` word for ``specificHeatSpec``.

    janaf raises ValueError: v13 cannot build it for a solid, and writing eConst
    in its place (as before) silently replaced the user's Cp. A stored ePower /
    eIcoTabulated variant (MOD-016) overrides the word later, so it is not refused.
    """
    word = SOLID_THERMO_BY_SPEC.get(_specValue(specificHeatSpec))
    if word is None:
        if _thermoVariant(db, path):
            return 'eConst'
        raise ValueError(_solidJanafMessage(_materialName(db, path)))
    return word


def solidThermoProblems(db, path):
    """Every reason the heSolidThermo of the solid at ``path`` cannot be
    written ([] = writable): a janaf specific heat, or a Cv / kappa table v13
    would refuse. The field-based constSolidThermo family is checked by
    constSolidThermoDict and is not looked at here."""
    from foamflow.base.material import solid_tables
    if solidModel(db, path) != 'heSolidThermo':
        return []
    name = _materialName(db, path)
    try:
        cp = db.getValue(path + '/specificHeat/specification')
        tr = db.getValue(path + '/transport/specification')
    except (LookupError, TypeError, ValueError):
        return []
    out = []
    if not _thermoVariant(db, path):
        if cp == 'janaf':
            out.append(_solidJanafMessage(name))
        elif cp == 'table':
            out += [f"Material '{name}': {p}" for p in solid_tables.problems(
                solid_tables.readRows(db, path + solid_tables.CV_TABLE), 'specific heat Cv', spanTstd=True)]
    if tr == 'table' and not _transportVariant(db, path):
        out += [f"Material '{name}': {p}" for p in solid_tables.problems(
            solid_tables.readRows(db, path + solid_tables.KAPPA_TABLE), 'thermal conductivity')]
    return out


def applySolidTables(db, path, specificHeatSpec, transportSpec, mix):
    """6.3 / 6.4: the eIcoTabulated Cv table and the tabulatedSolid kappa table.

    eIcoTabulatedThermo.C:36-60 reads thermodynamics { hf; sf; Cv {values ...;} };
    tabulatedSolidTransport.C:36-46 reads transport { kappa {values ...;} }. A
    table v13 would refuse raises ValueError naming the material. Runs before
    applySolidVariants, whose stored ePower / constAniso... leaves still win.
    """
    from foamflow.base.material import solid_tables
    name = _materialName(db, path)
    if _specValue(specificHeatSpec) == 'table' and not _thermoVariant(db, path):
        rows = solid_tables.readRows(db, path + solid_tables.CV_TABLE)
        found = solid_tables.problems(rows, 'specific heat Cv', spanTstd=True)
        if found:
            raise ValueError(f"Material '{name}': " + ' '.join(found))
        hf = db.getValue(path + '/standardStateEnthalpy') if db.exists(path + '/standardStateEnthalpy') else '0'
        mix['thermodynamics'] = {'hf': hf, 'sf': standardEntropy(db, path),
                                 'Cv': {'values': solid_tables.foamValues(rows)}}
    if _specValue(transportSpec) == 'table' and not _transportVariant(db, path):
        rows = solid_tables.readRows(db, path + solid_tables.KAPPA_TABLE)
        found = solid_tables.problems(rows, 'thermal conductivity')
        if found:
            raise ValueError(f"Material '{name}': " + ' '.join(found))
        mix['transport'] = {'kappa': {'values': solid_tables.foamValues(rows)}}


# ---------------------------------------------------------------------------
# GAP-V02-13, -14 (hPower / ePower), GAP-V02-15 (linear equation of state),
# GAP-V02-20 (constant transport kappa). New block; the function above is wrapped.
# ---------------------------------------------------------------------------

#: hPowerThermo.C:30-47 / ePowerThermo.C read C0, n0, Tref and hf from `thermodynamics`.
POWER_THERMO_VARIANTS = ('power',)
POWER_COEFFS = ('C0', 'n0', 'Tref')
#: linear.C:36-40 reads psi and rho0 from `equationOfState` (rho = rho0 + psi*p, linearI.H:70).
LINEAR_COEFFS = ('psi', 'rho0')


def applyFluidExtras(data, db, path):
    """hPower/ePower thermo, linear EOS and a constant-transport kappa on a built fluid dict."""
    if not isinstance(data, dict) or not isinstance(data.get('thermoType'), dict):
        return data
    thermo, mix = data['thermoType'], data.get('mixture')
    if not isinstance(mix, dict) or thermo.get('mixture') != 'pureMixture':
        return data
    name = _materialName(db, path)
    if _leaf(db, path, 'eosVariant') == 'linear':
        coeffs = _named(db, path, 'eosCoeffs', LINEAR_COEFFS, ())
        thermo['equationOfState'] = 'linear'
        thermo['type'] = 'heRhoThermo'   # a prebuilt psiThermo has no linear (rhoFluidThermos only)
        mix['equationOfState'] = coeffs
    if _leaf(db, path, 'fluidThermoModel') == 'power':
        if thermo.get('thermo') not in ('hConst', 'eConst', 'hPower', 'ePower'):
            raise ValueError(f"Material '{name}': the power thermo replaces a constant specific heat only.")
        coeffs = _named(db, path, 'fluidThermoCoeffs', POWER_COEFFS, ())
        internal = 'nternalEnergy' in str(thermo.get('energy', ''))
        thermo['thermo'] = 'ePower' if internal else 'hPower'
        old = mix.get('thermodynamics') or {}
        mix['thermodynamics'] = {**coeffs, 'hf': old.get('Hf', old.get('hf', 0))}
    kappa = _leaf(db, path, 'constKappa')
    if kappa and thermo.get('transport') == 'const' and isinstance(mix.get('transport'), dict):
        try:
            value = float(kappa)
        except ValueError:
            raise ValueError(f"Material '{name}': the constant conductivity '{kappa}' is not a number.")
        if value <= 0:
            raise ValueError(f"Material '{name}': the constant conductivity must be positive.")
        tr = {k: v for k, v in mix['transport'].items() if k != 'Pr'}
        tr['kappa'] = kappa
        mix['transport'] = tr   # constTransport.C:40-56: exactly one of Pr or kappa
    return data


_applyFluidVariantsBase = applyFluidVariants


def applyFluidVariants(data, db, path):  # noqa: F811
    return applyFluidExtras(_applyFluidVariantsBase(data, db, path), db, path)
