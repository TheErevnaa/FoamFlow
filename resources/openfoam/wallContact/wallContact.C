#include "wallContact.H"
#include "rigidBodyModel.H"
#include "rigidBodyModelState.H"
#include "addToRunTimeSelectionTable.H"
#include "OFstream.H"
#include "OSspecific.H"
#include "mathematicalConstants.H"

namespace Foam
{
namespace RBD
{
namespace restraints
{
    defineTypeNameAndDebug(wallContact, 0);

    addToRunTimeSelectionTable(restraint, wallContact, dictionary);
}
}
}

Foam::RBD::restraints::wallContact::wallContact
(
    const word& name,
    const dictionary& dict,
    const rigidBodyModel& model
)
:
    restraint(name, dict, model)
{
    read(dict);
}

Foam::RBD::restraints::wallContact::~wallContact()
{}

void Foam::RBD::restraints::wallContact::restrain
(
    scalarField& tau,
    Field<spatialVector>& fx,
    const rigidBodyModelState& state
) const
{
    const point p = bodyPoint(refAttachmentPt_);
    const scalar vn = (bodyPointVelocity(refAttachmentPt_).l() & wallNormal_);
    const scalar g = ((p - wallPoint_) & wallNormal_);

    scalar F = 0;

    const scalar x = gOnset_ - g;
    if (x > 0)
    {
        F += max(scalar(0), stiffness_*x - damping_*vn);
    }

    if (lubrication_ != "none" && g < gResolved_)
    {
        const scalar gl = max(g, gFloor_);
        if (lubrication_ == "sphere")
        {
            F += -6*constant::mathematical::pi*viscosity_*sqr(radius_)*vn
                *(1/gl - 1/gResolved_);
        }
        else
        {
            F += -(3*sqrt(2.0)*constant::mathematical::pi)*viscosity_
                *pow(radius_, 1.5)*width_*vn
                *(pow(gl, -1.5) - pow(gResolved_, -1.5));
        }
    }

    const vector force(F*wallNormal_);
    const vector moment(p ^ force);

    fx[masterBodyIndex_] += spatialVector(moment, force);

    if (log_)
    {
        const fileName dir("postProcessing/wallContact");
        mkDir(dir);
        OFstream os(dir/(name_ + ".dat"), IOstream::ASCII, IOstream::currentVersion, IOstream::UNCOMPRESSED, true);
        os.precision(12);
        os << state.t() << ' ' << g << ' ' << vn << ' ' << F << nl;
    }
}

bool Foam::RBD::restraints::wallContact::read(const dictionary& dict)
{
    restraint::read(dict);

    coeffs_.lookup("refAttachmentPt") >> refAttachmentPt_;
    coeffs_.lookup("wallPoint") >> wallPoint_;
    coeffs_.lookup("wallNormal") >> wallNormal_;
    wallNormal_ /= mag(wallNormal_) + vSmall;
    coeffs_.lookup("contactOnsetGap") >> gOnset_;
    coeffs_.lookup("stiffness") >> stiffness_;
    coeffs_.lookup("damping") >> damping_;

    lubrication_ = coeffs_.lookupOrDefault<word>("lubrication", "none");
    if (lubrication_ != "none" && lubrication_ != "sphere" && lubrication_ != "cylinder")
    {
        FatalErrorInFunction
            << "lubrication must be none, sphere or cylinder, not "
            << lubrication_ << exit(FatalError);
    }
    viscosity_ = coeffs_.lookupOrDefault<scalar>("viscosity", 0);
    radius_ = coeffs_.lookupOrDefault<scalar>("radius", 0);
    width_ = coeffs_.lookupOrDefault<scalar>("width", 1);
    gResolved_ = coeffs_.lookupOrDefault<scalar>("resolvedGap", 0);
    gFloor_ = coeffs_.lookupOrDefault<scalar>("gapFloor", gOnset_);
    log_ = coeffs_.lookupOrDefault<Switch>("log", true);

    return true;
}

void Foam::RBD::restraints::wallContact::write(Ostream& os) const
{
    restraint::write(os);

    writeEntry(os, "refAttachmentPt", refAttachmentPt_);
    writeEntry(os, "wallPoint", wallPoint_);
    writeEntry(os, "wallNormal", wallNormal_);
    writeEntry(os, "contactOnsetGap", gOnset_);
    writeEntry(os, "stiffness", stiffness_);
    writeEntry(os, "damping", damping_);
    writeEntry(os, "lubrication", lubrication_);
    writeEntry(os, "viscosity", viscosity_);
    writeEntry(os, "radius", radius_);
    writeEntry(os, "width", width_);
    writeEntry(os, "resolvedGap", gResolved_);
    writeEntry(os, "gapFloor", gFloor_);
}
