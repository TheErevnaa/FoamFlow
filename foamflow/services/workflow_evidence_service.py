# -*- coding: utf-8 -*-
import json
import logging
import time
import re
from pathlib import Path
from typing import List, Dict, Any, Optional

from foamflow.openfoam.file_system import FileSystem
from foamflow.services.workflow_state_service import WorkflowStateService, RunState

logger = logging.getLogger(__name__)

class WorkflowEvidenceService:
    _events: List[Dict[str, Any]] = []

    @classmethod
    def reset(cls):
        """Clear accumulated events so they don't bleed across project loads."""
        cls._events.clear()

    @classmethod
    def record_event(cls, name: str, details: Optional[Dict[str, Any]] = None):
        cls._events.append({
            "timestamp": time.time(),
            "event": name,
            "details": details or {}
        })

    @classmethod
    def record_screenshot(cls, name: str, widget_or_screen=None) -> Optional[Path]:
        """Grabs a screenshot of the main window or screen, saving it to screenshots/ folder."""
        root = FileSystem.caseRoot()
        if not root:
            return None
        
        sc_dir = root.parent / "workflow_certification" / "screenshots"
        sc_dir.mkdir(parents=True, exist_ok=True)
        path = sc_dir / f"{name}.png"
        
        try:
            # Grabbing standard Qt main window if widget_or_screen is not provided
            from foamflow.app import app
            if app.window:
                pixmap = app.window.grab()
                pixmap.save(str(path))
                cls.record_event("screenshot_captured", {"name": name, "path": str(path)})
                return path
        except Exception as e:
            logger.error(f"Failed to capture screenshot {name}: {e}")
        return None

    @classmethod
    async def generate_report(cls) -> Path:
        """Generates all Plan 0 evidence trace JSONs and the HTML index.html report."""
        root = FileSystem.caseRoot()
        if not root:
            raise RuntimeError("No case root loaded to generate evidence report.")
            
        cert_dir = root.parent / "workflow_certification"
        cert_dir.mkdir(parents=True, exist_ok=True)
        
        # 1. Generate db_audit.json
        await cls.write_db_audit(cert_dir / "db_audit.json")
        
        # 2. Generate workflow_trace.json
        await cls.write_workflow_trace(cert_dir / "workflow_trace.json")
        
        # 3. Generate index.html
        html_path = cert_dir / "index.html"
        await cls.write_html_report(html_path)
        
        # 4. Generate manifest.json
        manifest_path = cert_dir / "manifest.json"
        await cls.write_manifest(manifest_path)
        
        # Clear events after the report has been fully written so stale
        # events don't bleed into the next project's report.
        cls.reset()
        
        return html_path

    @classmethod
    async def write_db_audit(cls, path: Path):
        from foamflow.coredb import coredb
        db_ok = coredb.loaded()
        db = coredb.CoreDB() if db_ok else None
        
        def check_path(xpath) -> str:
            if not db_ok or db is None:
                return "database_not_loaded"
            try:
                elem = db.getElement(xpath)
                if elem is not None:
                    if len(elem) == 0 and (elem.text is None or elem.text.strip() == ""):
                        return "empty"
                    return "present"
                return "empty"
            except Exception:
                return "missing"

        audit = {
            "audited_at": time.ctime(),
            "db_areas": {
                "general": check_path('/general/flowType'),
                "boundary": "present" if db_ok and db.getBoundaryConditions("") else "empty",
                "materials": check_path('/materials'),
                "turbulence": check_path('/models/turbulenceModels/modelKey'),
                "monitors": check_path('/models/monitors'),
                "reports": check_path('/models/reports'),
                "runConditions": check_path('/runCalculation/runConditions')
            }
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(audit, f, indent=2)

    @staticmethod
    def _case_name() -> str:
        """Return stable case identity from project metadata.

        Priority order:
        1. Project name from CoreDB (/general/projectName)
        2. Physics family name from solver adapter
        3. 'unknown_case' fallback
        """
        # Priority 1: Project name from CoreDB
        try:
            from foamflow.coredb import coredb
            db = coredb.CoreDB()
            project_name = db.getValue('/general/projectName')
            if project_name and project_name.strip():
                return project_name.strip()
        except Exception:
            pass
        # Priority 2: Physics family name
        try:
            from foamflow.openfoam.solver import findSolver
            family = findSolver().physics_family
            if family:
                return family
        except Exception:
            pass
        return 'unknown_case'

    @staticmethod
    def _runtime_info() -> Dict[str, str]:
        """Derive OpenFOAM version + execution environment instead of hardcoding (M-19)."""
        version = "13"
        environment = "Native"
        try:
            from foamflow_core.environment_manager import (
                EnvironmentManager, WSLExecutor, NativeExecutor,
            )
            executor = EnvironmentManager.instance().get_executor()
            if isinstance(executor, WSLExecutor):
                environment = "WSL"
            elif isinstance(executor, NativeExecutor):
                environment = "Native"
            else:
                environment = type(executor).__name__.replace("Executor", "")
            cfg = getattr(executor, "_config", None)
            if cfg is not None and getattr(cfg, "version", None):
                version = str(cfg.version)
        except Exception:
            pass
        return {"openfoam_version": f"Foundation v{version}", "environment": environment}

    @classmethod
    async def write_workflow_trace(cls, path: Path):
        snap = WorkflowStateService.snapshot()
        trace = {
            "workflow_certified": snap.run_state == RunState.RUN_COMPLETED,
            "case_id": cls._case_name(),
            "case_root": str(FileSystem.caseRoot()),
            "runtime": cls._runtime_info(),
            "states": snap.to_dict(),
            "events": cls._events
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(trace, f, indent=2)

    @classmethod
    async def write_manifest(cls, path: Path):
        manifest = {
            "generated_at": time.ctime(),
            "manifest_version": "1.0",
            "files": [
                "index.html",
                "manifest.json",
                "db_audit.json",
                "workflow_trace.json",
                "workflow_state_trace.json"
            ]
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)

    @classmethod
    async def write_html_report(cls, path: Path):
        snap = WorkflowStateService.snapshot()
        certified = snap.run_state == RunState.RUN_COMPLETED
        verdict = "PASS" if certified else "INCOMPLETE"
        verdict_badge_class = "badge-success" if certified else "badge-warning"
        
        # Parse residuals and Courant number from stdout.log
        root = FileSystem.caseRoot()
        stdout_path = root / "stdout.log" if root else None
        
        iterations = []
        residuals = {}
        courant_means = []
        courant_maxs = []
        
        if stdout_path and stdout_path.is_file():
            try:
                with open(stdout_path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
                
                curr_iter = 0
                for line in lines:
                    if line.startswith("Time ="):
                        try:
                            curr_iter = int(line.split("=")[1].strip())
                        except Exception:
                            curr_iter += 1
                        iterations.append(curr_iter)
                        
                    elif "Solving for" in line:
                        match = re.search(r"Solving for\s+([a-zA-Z0-9_\-]+),\s+Initial residual\s*=\s*([0-9eE\.\-\+]+)", line)
                        if match:
                            field = match.group(1)
                            res_val = float(match.group(2))
                            if field not in residuals:
                                residuals[field] = []
                            residuals[field].append(res_val)
                            
                    elif "Courant Number" in line:
                        match = re.search(r"mean:\s*([0-9eE\.\-\+]+)\s*max:\s*([0-9eE\.\-\+]+)", line)
                        if match:
                            courant_means.append(float(match.group(1)))
                            courant_maxs.append(float(match.group(2)))
            except Exception as e:
                logger.error(f"Failed to parse residuals for HTML report: {e}")
        
        # Dynamically list screenshots
        sc_dir = path.parent / "screenshots"
        screenshot_cards = []
        if sc_dir.is_dir():
            for f in sorted(sc_dir.iterdir()):
                if f.is_file() and f.suffix.lower() == ".png":
                    name = f.stem.replace("_", " ").title()
                    rel_path = f"screenshots/{f.name}"
                    screenshot_cards.append(f"""
            <div class="screenshot-card">
                <h3>{name}</h3>
                <img src="{rel_path}" alt="{name}">
            </div>""")
        
        # Fallback to hardcoded ones if empty
        if not screenshot_cards:
            for name, file in [("001. Project Open", "001_project_open.png"),
                               ("002. Mesh Loaded", "002_mesh_loaded.png"),
                               ("007. Generate Config", "007_generate_config.png"),
                               ("014. Parallel Run Started", "014_parallel_run_started.png")]:
                screenshot_cards.append(f"""
            <div class="screenshot-card">
                <h3>{name}</h3>
                <img src="screenshots/{file}" alt="{name}" onerror="this.src='https://placehold.co/400x300?text={name}+Here'">
            </div>""")
            
        screenshot_grid = "\n".join(screenshot_cards)
        
        residuals_json = json.dumps(residuals)
        courant_means_json = json.dumps(courant_means)
        courant_maxs_json = json.dumps(courant_maxs)
        labels_json = json.dumps(iterations)

        html = f"""<!DOCTYPE html>
<html>
<head>
    <title>OpenFOAM 13 GUI Workflow Certification Report</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; line-height: 1.6; padding: 40px; background-color: #f8f9fa; color: #212529; }}
        .container {{ max-width: 900px; margin: 0 auto; background: white; padding: 40px; border-radius: 8px; box-shadow: 0 4px 6px rgba(0,0,0,0.1); }}
        h1, h2, h3 {{ color: #007bff; }}
        .badge {{ display: inline-block; padding: .25em .4em; font-size: 75%; font-weight: 700; line-height: 1; text-align: center; white-space: nowrap; vertical-align: baseline; border-radius: .25rem; }}
        .badge-success {{ color: #fff; background-color: #28a745; }}
        .badge-warning {{ color: #212529; background-color: #ffc107; }}
        table {{ width: 100%; margin-bottom: 1rem; color: #212529; border-collapse: collapse; }}
        table th, table td {{ padding: .75rem; vertical-align: top; border-top: 1px solid #dee2e6; }}
        table th {{ background-color: #f1f3f5; border-bottom: 2px solid #dee2e6; }}
        .screenshot-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 20px; margin-top: 20px; }}
        .screenshot-card {{ border: 1px solid #dee2e6; padding: 10px; border-radius: 4px; background: #f8f9fa; }}
        .screenshot-card img {{ width: 100%; border-radius: 2px; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>OpenFOAM 13 Workflow Certification Report</h1>
        <p><strong>Verdict:</strong> <span class="badge {verdict_badge_class}">{verdict}</span></p>
        <p><strong>Generated At:</strong> {time.ctime()}</p>
        
        <h2>Workflow State Dimensions</h2>
        <table>
            <tr><th>Dimension</th><th>State</th></tr>
            <tr><td>Mesh State</td><td>{snap.mesh_state.value}</td></tr>
            <tr><td>Setup State</td><td>{snap.setup_state.value}</td></tr>
            <tr><td>Base Config State</td><td>{snap.canonical_config_state.value}</td></tr>
            <tr><td>Parallel Workspace State</td><td>{snap.parallel_workspace_state.value}</td></tr>
            <tr><td>Run State</td><td>{snap.run_state.value}</td></tr>
            <tr><td>Evidence State</td><td>{snap.evidence_state.value}</td></tr>
        </table>

        <h2>Solver Execution Command Details</h2>
        <pre><code>findSolver() -> {snap.metadata.get('last_solver_mode', 'incompressible_single_phase')}</code></pre>

        <h2>Convergence &amp; Courant Number Monitor</h2>
        <div style="width: 100%; margin-bottom: 30px;">
            <canvas id="residualsChart" style="max-height: 400px;"></canvas>
        </div>
        <div style="width: 100%; margin-bottom: 30px;">
            <canvas id="courantChart" style="max-height: 300px;"></canvas>
        </div>

        <h2>Chronological Screenshots</h2>
        <div class="screenshot-grid">
            {screenshot_grid}
        </div>
    </div>

    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <script>
        const resData = {residuals_json};
        const courantMeans = {courant_means_json};
        const courantMaxs = {courant_maxs_json};
        const labels = {labels_json};

        if (labels.length > 0) {{
            const resDatasets = Object.keys(resData).map(field => {{
                const colors = {{
                    'p': '#007bff', 'U': '#28a745', 'Ux': '#28a745', 'Uy': '#dc3545', 'Uz': '#ffc107',
                    'k': '#17a2b8', 'epsilon': '#6610f2', 'omega': '#fd7e14', 'nut': '#6c757d'
                }};
                return {{
                    label: field,
                    data: resData[field],
                    borderColor: colors[field] || '#' + Math.floor(Math.random()*16777215).toString(16),
                    fill: false,
                    tension: 0.1
                }};
            }});

            new Chart(document.getElementById('residualsChart'), {{
                type: 'line',
                data: {{
                    labels: labels,
                    datasets: resDatasets
                }},
                options: {{
                    responsive: true,
                    plugins: {{
                        title: {{ display: true, text: 'Residuals History' }}
                    }},
                    scales: {{
                        y: {{
                            type: 'logarithmic',
                            display: true,
                            position: 'left',
                            title: {{ display: true, text: 'Residual Value' }}
                        }},
                        x: {{
                            title: {{ display: true, text: 'Iteration / Step' }}
                        }}
                    }}
                }}
            }});

            if (courantMeans.length > 0) {{
                new Chart(document.getElementById('courantChart'), {{
                    type: 'line',
                    data: {{
                        labels: labels.slice(0, courantMeans.length),
                        datasets: [
                            {{
                                label: 'Mean Co',
                                data: courantMeans,
                                borderColor: '#17a2b8',
                                fill: false
                            }},
                            {{
                                label: 'Max Co',
                                data: courantMaxs,
                                borderColor: '#fd7e14',
                                fill: false
                            }}
                        ]
                    }},
                    options: {{
                        responsive: true,
                        plugins: {{
                            title: {{ display: true, text: 'Courant Number History' }}
                        }},
                        scales: {{
                            y: {{
                                title: {{ display: true, text: 'Courant Number' }}
                            }},
                            x: {{
                                title: {{ display: true, text: 'Iteration / Step' }}
                            }}
                        }}
                    }}
                }});
            }} else {{
                document.getElementById('courantChart').style.display = 'none';
            }}
        }} else {{
            document.getElementById('residualsChart').parentNode.innerHTML = '<p style="color: #6c757d; font-style: italic;">No solver run history found in logs to plot.</p>';
            document.getElementById('courantChart').style.display = 'none';
        }}
    </script>
</body>
</html>
"""
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        cls.record_event("report_generated", {"path": str(path)})
