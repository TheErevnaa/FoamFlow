#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Configure OpenFOAM 13 environment settings.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

# Add project root to path so we can import foamflow and foamflow_core
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from foamflow.coredb.app_settings import AppSettings
from foamflow_core.environment_manager import EnvironmentManager

async def main():
    parser = argparse.ArgumentParser(description="Configure OpenFOAM 13 environment settings in AppSettings.")
    parser.add_argument("--mode", required=True, choices=["wsl", "native", "container"], help="Execution mode")
    parser.add_argument("--distro", default="", help="WSL distro name")
    parser.add_argument("--bashrc", default="/opt/openfoam13/etc/bashrc", help="bashrc file path inside target environment")
    parser.add_argument("--install-path", default="/opt/openfoam13", help="OpenFOAM install path")
    parser.add_argument("--container-image", default="", help="Container image name")
    parser.add_argument("--container-engine", default="docker", choices=["docker", "apptainer"], help="Container engine")
    parser.add_argument("--wsl-user", default="foamuser", help="WSL user to run commands as")

    args = parser.parse_args()

    # 1. Initialize AppSettings
    AppSettings.setup("FoamFlow")

    # 2. Update settings
    AppSettings.setV13Environment(
        exec_mode=args.mode,
        wsl_distro=args.distro,
        bashrc=args.bashrc,
        install_path=args.install_path,
        container_image=args.container_image,
        container_engine=args.container_engine,
        wsl_user=args.wsl_user
    )

    # 3. Reload EnvironmentManager
    em = EnvironmentManager.instance()
    em.reload()

    # 4. Run environment validation
    executor = em.get_executor()
    val_result = await executor.validate()

    # 5. Output JSON result
    result = {
        "valid": val_result.valid,
        "version_string": val_result.version_string,
        "error_message": val_result.error_message,
        "mode": args.mode,
        "distro": args.distro,
        "bashrc": args.bashrc,
        "install_path": args.install_path
    }

    print(json.dumps(result, indent=2))

    if not val_result.valid:
        sys.exit(1)
    else:
        sys.exit(0)

if __name__ == "__main__":
    asyncio.run(main())
