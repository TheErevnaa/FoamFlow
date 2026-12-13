/*---------------------------------------------------------------------------*\
    FoamFlow wallContact rigid-body restraint (OpenFOAM 13, Foundation).

    A one-sided soft-sphere contact between one point of a rigid body and a
    plane wall, for a body that bounces on the wall (plan WP3.3).  Stock
    OpenFOAM 13 has no restraint that is both one-sided and damped only in
    contact (linearSpring keeps its damper on at every distance), and none
    that sees the body state; this one is evaluated by the rigid-body solver
    at every outer iteration of every step, so contact is resolved inside the
    step, not once per remesher chunk.

    With g the gap (distance of the point from the wall plane along its
    normal n, positive in the fluid) and vn the normal speed of the point:

        contact   x = gOnset - g > 0:   F = max(0, k x - c vn)         [vn < 0 closing]
        lubrication (optional), g < gResolved (analytic film force, minus its
                    value at gResolved so that it is zero where the mesh
                    takes over and nothing is counted twice):
          sphere    F = -6 pi mu R^2 vn (1/gl - 1/gResolved)
          cylinder  F = -3 sqrt(2) pi mu R^1.5 W vn (gl^-1.5 - gResolved^-1.5)
        with gl = max(g, gFloor); the force acts along n through the point.

    k, c from the dry restitution e and the contact time Tc of the linear
    spring-dashpot with effective mass m (damped oscillator, half period Tc):
        k = m (pi^2 + ln^2 e)/Tc^2,   c = -2 m ln e / Tc.

    The state of the last evaluation of every time is appended to
    postProcessing/wallContact/<name>.dat (t gap vn force) for the report.
\*---------------------------------------------------------------------------*/

#ifndef wallContact_RBD_restraint_H
#define wallContact_RBD_restraint_H

#include "rigidBodyRestraint.H"
#include "Switch.H"

namespace Foam
{
namespace RBD
{
namespace restraints
{

class wallContact
:
    public restraint
{
    point refAttachmentPt_;     // body point that touches the wall (global, reference configuration)
    point wallPoint_;
    vector wallNormal_;         // unit, into the fluid
    scalar gOnset_;             // gap where the contact force starts
    scalar stiffness_;          // N/m
    scalar damping_;            // N s/m
    word lubrication_;          // none | sphere | cylinder
    scalar viscosity_;          // dynamic viscosity mu [Pa s]
    scalar radius_;             // R
    scalar width_;              // W (cylinder: length in the empty direction)
    scalar gResolved_;          // lubrication acts below this gap
    scalar gFloor_;             // lubrication gap is clamped at this value
    Switch log_;

public:

    TypeName("wallContact");

    wallContact
    (
        const word& name,
        const dictionary& dict,
        const rigidBodyModel& model
    );

    virtual autoPtr<restraint> clone() const
    {
        return autoPtr<restraint>(new wallContact(*this));
    }

    virtual ~wallContact();

    virtual void restrain
    (
        scalarField& tau,
        Field<spatialVector>& fx,
        const rigidBodyModelState& state
    ) const;

    virtual bool read(const dictionary& dict);

    virtual void write(Ostream&) const;
};

} // End namespace restraints
} // End namespace RBD
} // End namespace Foam

#endif
