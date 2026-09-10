# -*- coding: utf-8 -*-
"""Reaction mechanism importer.

Parses OpenFOAM dictionary-style reaction files and populates CoreDB
reaction mechanism data.
"""
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


class ReactionImportResult:
    """Result of a reaction mechanism import."""
    
    def __init__(self):
        self.reactions = []
        self.warnings = []
        self.errors = []
        self.source_format = ''
        self.reaction_count = 0


class ReactionMechanismImporter:
    """Import reaction mechanism data from OpenFOAM dictionary files."""

    SUPPORTED_REACTION_TYPES = {
        'irreversibleArrhenius',
        'reversibleArrhenius',
        'nonEquilibriumReversibleArrhenius',
    }

    def parse(self, file_path: str) -> ReactionImportResult:
        """Parse an OpenFOAM reaction mechanism file.

        Supports both single-reaction format:
            reaction { reaction "..."; }
        and reaction-list format:
            reactions { name { type ...; reaction "..."; A ...; beta ...; Ta ...; } }

        Args:
            file_path: Path to the reaction file.

        Returns:
            ReactionImportResult with parsed data.
        """
        result = ReactionImportResult()
        path = Path(file_path)
        
        if not path.exists():
            result.errors.append(f'File not found: {file_path}')
            return result

        try:
            from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
            parsed = ParsedParameterFile(str(path), doMacroExpansion=False)
            content = parsed.content
        except ImportError:
            result.errors.append('PyFoam is required for reaction file import')
            return result
        except Exception as e:
            result.errors.append(f'Parse error: {str(e)}')
            return result

        # Detect format
        if 'reaction' in content and isinstance(content['reaction'], dict):
            # Single-reaction format
            result.source_format = 'single'
            rxn = self._parse_single_reaction(content['reaction'])
            if rxn:
                result.reactions.append(rxn)
        elif 'reactions' in content and isinstance(content['reactions'], dict):
            # Reaction-list format
            result.source_format = 'list'
            for name, block in content['reactions'].items():
                if isinstance(block, dict):
                    rxn = self._parse_reaction_block(name, block)
                    if rxn:
                        result.reactions.append(rxn)
                    else:
                        result.warnings.append(f'Could not parse reaction "{name}"')
        else:
            # Try to parse the entire content as reactions
            result.source_format = 'unknown'
            for key in content:
                if key in ('FoamFile', 'version', 'format', 'class', 'object', 'location'):
                    continue
                if isinstance(content[key], dict):
                    rxn = self._parse_reaction_block(key, content[key])
                    if rxn:
                        result.reactions.append(rxn)

        result.reaction_count = len(result.reactions)
        return result

    def _parse_single_reaction(self, block: dict) -> dict:
        """Parse a single reaction block."""
        equation = block.get('reaction', '')
        if isinstance(equation, str):
            equation = equation.strip('"')
        return {
            'id': 'reaction',
            'type': block.get('type', 'irreversibleArrhenius'),
            'equation': equation,
            'A': float(block.get('A', 0)),
            'beta': float(block.get('beta', 0)),
            'Ta': float(block.get('Ta', 0)),
            'enabled': True,
        }

    def _parse_reaction_block(self, name: str, block: dict) -> dict:
        """Parse a named reaction block."""
        equation = block.get('reaction', '')
        if isinstance(equation, str):
            equation = equation.strip('"')
        
        rxn_type = block.get('type', 'irreversibleArrhenius')
        if rxn_type not in self.SUPPORTED_REACTION_TYPES:
            # Still import it, but warn
            pass
            
        return {
            'id': name,
            'type': rxn_type,
            'equation': equation,
            'A': float(block.get('A', 0)),
            'beta': float(block.get('beta', 0)),
            'Ta': float(block.get('Ta', 0)),
            'enabled': True,
        }
