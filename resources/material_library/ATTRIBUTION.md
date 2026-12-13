# Attribution and licences

FoamFlow's material library is **derived data**: it was generated offline by the scripts in
`FoamFlow_V1.0/tools/material_library/` from the third-party sources below, then fitted, tabulated and
re-formatted (`foamflow-material/1`). Nothing in the library needs the sources at run time. The library
is distributed with FoamFlow under GPL-3.0; the source licences below are all GPL-compatible, and their
notices must be kept with any redistribution of the library.

| Source | Used for | Licence |
|---|---|---|
| CoolProp 8.0.0 | 318 fluids (pure, mixtures, incompressible, humid air) | MIT |
| ht 1.2.0 (Caleb Bell) | 297 solids (design values from ASHRAE 2013, DIN EN 12524, VDI Heat Atlas) | MIT |
| NIST Cryogenic Material Properties | 20 solids, 4-300 K fits | US Government work, NIST disclaimer |
| Hand-cited primary literature (curate_pcm.py, extract_pcm.py) | 1 curated phase-change materials (pcm/) | numerical facts, cited per value |
| NASA Glenn `thermo.inp` (NASA CEA) | 1269 gas-phase species | Apache-2.0 (US Government work) |

## CoolProp (MIT)

Citation: Bell, I. H., Wronski, J., Quoilin, S., Lemort, V. (2014). Pure and Pseudo-pure Fluid
Thermophysical Property Evaluation and the Open-Source Thermophysical Property Library CoolProp.
*Industrial & Engineering Chemistry Research*, 53(6), 2498-2508. doi:10.1021/ie4033999

Each fluid's own equation-of-state, viscosity and conductivity papers are listed in
`references.bib` and in the `references` section of its JSON file (CoolProp-documented sources).

```text
MIT License

Copyright (c) 2012-2018 Ian H. Bell and other CoolProp developers

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## ht (MIT)

ht: Heat transfer component of the Chemical Engineering Design Library, Caleb Bell,
https://github.com/CalebBell/ht. Values come from: ASHRAE Handbook Fundamentals 2013 (130 entries); DIN EN 12524:2000 (129 entries); VDI Heat Atlas 2010 (38 entries).

```text
Copyright (C) 2016, Caleb Bell <Caleb.Andrew.Bell@gmail.com>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## NIST Cryogenic Material Properties (US Government work)

Source: NIST Cryogenic Technologies Group, https://trc.nist.gov/cryogenics/materials/materialproperties.htm
(references: https://trc.nist.gov/cryogenics/materials/references.htm). Pages used:

- https://trc.nist.gov/cryogenics/materials/3003F%20Aluminum/3003FAluminum_rev.htm
- https://trc.nist.gov/cryogenics/materials/304LStainless/304LStainless_rev.htm
- https://trc.nist.gov/cryogenics/materials/304Stainless/304Stainless_rev.htm
- https://trc.nist.gov/cryogenics/materials/310%20Stainless/310Stainless_rev.htm
- https://trc.nist.gov/cryogenics/materials/316Stainless/316Stainless_rev.htm
- https://trc.nist.gov/cryogenics/materials/5083%20Aluminum/5083Aluminum_rev.htm
- https://trc.nist.gov/cryogenics/materials/6061%20Aluminum/6061_T6Aluminum_rev.htm
- https://trc.nist.gov/cryogenics/materials/G-10%20CR%20Fiberglass%20Epoxy/G10CRFiberglassEpoxy_rev.htm
- https://trc.nist.gov/cryogenics/materials/Invar(Fe-36Ni)/Invar_rev.htm
- https://trc.nist.gov/cryogenics/materials/NickelSteel/NickelSteel_Fe2.25Ni)_rev.htm
- https://trc.nist.gov/cryogenics/materials/NickelSteel/NickelSteel_Fe3.25Ni)_rev.htm
- https://trc.nist.gov/cryogenics/materials/NickelSteel/NickelSteel_Fe5.0Ni)_rev.htm
- https://trc.nist.gov/cryogenics/materials/NickelSteel/NickelSteel_Fe9.0Ni)_rev.htm
- https://trc.nist.gov/cryogenics/materials/OFHC%20Copper/OFHC_Copper_rev1.htm
- https://trc.nist.gov/cryogenics/materials/Platinum/Platinum_rev.htm
- https://trc.nist.gov/cryogenics/materials/Polyamide%20(Nylon)/PolyamideNylon_rev.htm
- https://trc.nist.gov/cryogenics/materials/Polyimide%20Kapton/PolyimideKapton_rev.htm
- https://trc.nist.gov/cryogenics/materials/Polystyrene/polystyrenerev.html
- https://trc.nist.gov/cryogenics/materials/Polyurethane/polyurethanerev.html
- https://trc.nist.gov/cryogenics/materials/Teflon/Teflon_rev.htm

The following is excerpted from the NIST disclaimer page, https://www.nist.gov/disclaimer (retrieved
2026-11-06). Read the full page there; it governs.

* Data: NIST uses "its best efforts" to deliver a high-quality database but "makes no warranties to
  that effect"; NIST is not liable for errors or omissions in the data.
* Software: "NIST-developed software is expressly provided "AS IS."" NIST makes no warranty of any kind,
  express, implied or statutory, including merchantability, fitness for a particular purpose,
  non-infringement and data accuracy; users assume all risks of use.
* "Any mention of commercial products within NIST web pages is for information only; it does not imply
  recommendation or endorsement by NIST."
* "With the exception of material marked as copyrighted, information presented on NIST sites are
  considered public information" and may be distributed or copied (US Government work, 17 USC 105).
* The NIST Cryogenic Technologies Group pages used here state that the page is no longer being updated
  and data may be out of date. Values were fitted/tabulated by FoamFlow from the published NIST
  coefficients; any error introduced by that conversion is FoamFlow's, not NIST's.

## NASA Glenn thermodynamic data, `thermo.inp` (Apache-2.0)

McBride, B. J., Zehe, M. J., Gordon, S. (2002). NASA Glenn Coefficients for Calculating Thermodynamic
Properties of Individual Species. NASA/TP-2002-211556. Program: Gordon & McBride, NASA RP-1311.

File used: `data/thermo.inp` from https://github.com/nasa/cea, repository file commit `985fd33368b2334c4162a586c499e0ab41d12bd3`,
retrieved 2026-11-06, SHA-256 `fa7746572952d74e249e818a82a35c113829742fb421a308e167185528884363`.
Only gas-phase species were taken; coefficients were converted to the OpenFOAM `janaf` form.

Modifications: the NASA-9 polynomials were refitted to 7-coefficient JANAF form per temperature range
(see `models` in each species file for the fit error); gas-phase entries only.

### NOTICE.txt (nasa/cea, verbatim)

```text
CEA – Chemical Equilibrium with Applications

Copyright (c) 2025, United States Government as represented by the Administrator of the National Aeronautics and Space Administration
Licensed under the Apache License, Version 2.0.

## Data

### NASA CEA thermodynamic and transport databases
- Paths: data/thermo.inp, data/trans.inp, data/thermo.lib, data/trans.lib
- Source/References: NASA TP-2002-211556: https://ntrs.nasa.gov/api/citations/20020085330/downloads/20020085330.pdf

### NASA RP-1311 example inputs/outputs
- Paths: samples/*.inp, samples/*.out, source/bind/python/cea/samples/*.out
- Source/References: NASA RP-1311 Part 2: https://ntrs.nasa.gov/api/citations/19960044559/downloads/19960044559.pdf
```

### LICENSE (nasa/cea, Apache License 2.0, verbatim)

```text
Apache License

Version 2.0, January 2004

http://www.apache.org/licenses/

TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

1. Definitions.

"License" shall mean the terms and conditions for use, reproduction, and distribution as defined by Sections 1 through 9 of this document.

"Licensor" shall mean the copyright owner or entity authorized by the copyright owner that is granting the License.

"Legal Entity" shall mean the union of the acting entity and all other entities that control, are controlled by, or are under common control with that entity. For the purposes of this definition, "control" means (i) the power, direct or indirect, to cause the direction or management of such entity, whether by contract or otherwise, or (ii) ownership of fifty percent (50%) or more of the outstanding shares, or (iii) beneficial ownership of such entity.

"You" (or "Your") shall mean an individual or Legal Entity exercising permissions granted by this License.

"Source" form shall mean the preferred form for making modifications, including but not limited to software source code, documentation source, and configuration files.

"Object" form shall mean any form resulting from mechanical transformation or translation of a Source form, including but not limited to compiled object code, generated documentation, and conversions to other media types.

"Work" shall mean the work of authorship, whether in Source or Object form, made available under the License, as indicated by a copyright notice that is included in or attached to the work (an example is provided in the Appendix below).

"Derivative Works" shall mean any work, whether in Source or Object form, that is based on (or derived from) the Work and for which the editorial revisions, annotations, elaborations, or other modifications represent, as a whole, an original work of authorship. For the purposes of this License, Derivative Works shall not include works that remain separable from, or merely link (or bind by name) to the interfaces of, the Work and Derivative Works thereof.

"Contribution" shall mean any work of authorship, including the original version of the Work and any modifications or additions to that Work or Derivative Works thereof, that is intentionally submitted to Licensor for inclusion in the Work by the copyright owner or by an individual or Legal Entity authorized to submit on behalf of the copyright owner. For the purposes of this definition, "submitted" means any form of electronic, verbal, or written communication sent to the Licensor or its representatives, including but not limited to communication on electronic mailing lists, source code control systems, and issue tracking systems that are managed by, or on behalf of, the Licensor for the purpose of discussing and improving the Work, but excluding communication that is conspicuously marked or otherwise designated in writing by the copyright owner as "Not a Contribution."

"Contributor" shall mean Licensor and any individual or Legal Entity on behalf of whom a Contribution has been received by Licensor and subsequently incorporated within the Work.

2. Grant of Copyright License. Subject to the terms and conditions of this License, each Contributor hereby grants to You a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable copyright license to reproduce, prepare Derivative Works of, publicly display, publicly perform, sublicense, and distribute the Work and such Derivative Works in Source or Object form.

3. Grant of Patent License. Subject to the terms and conditions of this License, each Contributor hereby grants to You a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable (except as stated in this section) patent license to make, have made, use, offer to sell, sell, import, and otherwise transfer the Work, where such license applies only to those patent claims licensable by such Contributor that are necessarily infringed by their Contribution(s) alone or by combination of their Contribution(s) with the Work to which such Contribution(s) was submitted. If You institute patent litigation against any entity (including a cross-claim or counterclaim in a lawsuit) alleging that the Work or a Contribution incorporated within the Work constitutes direct or contributory patent infringement, then any patent licenses granted to You under this License for that Work shall terminate as of the date such litigation is filed.

4. Redistribution. You may reproduce and distribute copies of the Work or Derivative Works thereof in any medium, with or without modifications, and in Source or Object form, provided that You meet the following conditions:

    a. You must give any other recipients of the Work or Derivative Works a copy of this License; and
    b. You must cause any modified files to carry prominent notices stating that You changed the files; and
    c. You must retain, in the Source form of any Derivative Works that You distribute, all copyright, patent, trademark, and attribution notices from the Source form of the Work, excluding those notices that do not pertain to any part of the Derivative Works; and
    d. If the Work includes a "NOTICE" text file as part of its distribution, then any Derivative Works that You distribute must include a readable copy of the attribution notices contained within such NOTICE file, excluding those notices that do not pertain to any part of the Derivative Works, in at least one of the following places: within a NOTICE text file distributed as part of the Derivative Works; within the Source form or documentation, if provided along with the Derivative Works; or, within a display generated by the Derivative Works, if and wherever such third-party notices normally appear. The contents of the NOTICE file are for informational purposes only and do not modify the License. You may add Your own attribution notices within Derivative Works that You distribute, alongside or as an addendum to the NOTICE text from the Work, provided that such additional attribution notices cannot be construed as modifying the License.

    You may add Your own copyright statement to Your modifications and may provide additional or different license terms and conditions for use, reproduction, or distribution of Your modifications, or for any such Derivative Works as a whole, provided Your use, reproduction, and distribution of the Work otherwise complies with the conditions stated in this License.

5. Submission of Contributions. Unless You explicitly state otherwise, any Contribution intentionally submitted for inclusion in the Work by You to the Licensor shall be under the terms and conditions of this License, without any additional terms or conditions. Notwithstanding the above, nothing herein shall supersede or modify the terms of any separate license agreement you may have executed with Licensor regarding such Contributions.

6. Trademarks. This License does not grant permission to use the trade names, trademarks, service marks, or product names of the Licensor, except as required for reasonable and customary use in describing the origin of the Work and reproducing the content of the NOTICE file.

7. Disclaimer of Warranty. Unless required by applicable law or agreed to in writing, Licensor provides the Work (and each Contributor provides its Contributions) on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied, including, without limitation, any warranties or conditions of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A PARTICULAR PURPOSE. You are solely responsible for determining the appropriateness of using or redistributing the Work and assume any risks associated with Your exercise of permissions under this License.

8. Limitation of Liability. In no event and under no legal theory, whether in tort (including negligence), contract, or otherwise, unless required by applicable law (such as deliberate and grossly negligent acts) or agreed to in writing, shall any Contributor be liable to You for damages, including any direct, indirect, special, incidental, or consequential damages of any character arising as a result of this License or out of the use or inability to use the Work (including but not limited to damages for loss of goodwill, work stoppage, computer failure or malfunction, or any and all other commercial damages or losses), even if such Contributor has been advised of the possibility of such damages.

9. Accepting Warranty or Additional Liability. While redistributing the Work or Derivative Works thereof, You may choose to offer, and charge a fee for, acceptance of support, warranty, indemnity, or other liability obligations and/or rights consistent with this License. However, in accepting such obligations, You may act only on Your own behalf and on Your sole responsibility, not on behalf of any other Contributor, and only if You agree to indemnify, defend, and hold each Contributor harmless for any liability incurred by, or claims asserted against, such Contributor by reason of your accepting any such warranty or additional liability.

END OF TERMS AND CONDITIONS
```

## FoamFlow

The tools that generated this library (`FoamFlow_V1.0/tools/material_library/`) and the fitted
coefficients, tables and index files are FoamFlow work, released under GPL-3.0 together with FoamFlow.
