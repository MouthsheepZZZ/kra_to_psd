#!/usr/bin/env python3
"""
Krita to PSD Layer Property Converter

Reads Alpha Inheritance properties from .kra files and applies
corresponding Clipping Mask settings to .psd files.

Usage:
    python krita_to_psd.py <input.kra> <input.psd> [--dry-run] [--no-backup]
"""

import argparse
import shutil
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

try:
    from psd_tools import PSDImage
except ImportError:
    print("Error: psd-tools is required. Install it with: pip install psd-tools")
    sys.exit(1)


@dataclass
class KritaLayer:
    """Represents a layer from Krita with its properties."""
    name: str
    uuid: str
    inherit_alpha: bool
    node_type: str
    children: list = field(default_factory=list)  # List of KritaLayer


def parse_kra_layers(kra_path: str) -> list[KritaLayer]:
    """
    Parse .kra file and extract layer hierarchy with inheritAlpha properties.
    
    Args:
        kra_path: Path to the .kra file
        
    Returns:
        List of KritaLayer objects representing the layer tree
        
    Raises:
        zipfile.BadZipFile: If the file is not a valid ZIP archive
        KeyError: If maindoc.xml is not found in the archive
        ET.ParseError: If XML parsing fails
        ValueError: If required elements are not found
    """
    try:
        with zipfile.ZipFile(kra_path, 'r') as z:
            if 'maindoc.xml' not in z.namelist():
                raise KeyError("maindoc.xml not found in KRA archive")
            xml_content = z.read('maindoc.xml').decode('utf-8')
    except zipfile.BadZipFile as e:
        raise zipfile.BadZipFile(f"Invalid KRA file (not a valid ZIP archive): {e}")
    
    try:
        root = ET.fromstring(xml_content)
    except ET.ParseError as e:
        raise ET.ParseError(f"Failed to parse maindoc.xml: {e}")
    
    # Handle namespace - Krita uses {http://www.calligra.org/DTD/krita} namespace
    ns_prefix = '{http://www.calligra.org/DTD/krita}'
    
    # Find the IMAGE element (with namespace)
    image = root.find(f'{ns_prefix}IMAGE')
    if image is None:
        image = root.find('IMAGE')
    
    if image is None:
        raise ValueError("Could not find IMAGE element in maindoc.xml")
    
    # Find layers element
    layers_elem = image.find(f'{ns_prefix}layers')
    if layers_elem is None:
        layers_elem = image.find('layers')
    if layers_elem is None:
        raise ValueError("Could not find layers element in maindoc.xml")
    
    def parse_layer_element(elem) -> Optional[KritaLayer]:
        """Recursively parse a layer element."""
        node_type = elem.get('nodetype', '')
        
        # Skip reference images layer
        if node_type == 'referenceimages':
            return None
        
        name = elem.get('name', '')
        uuid = elem.get('uuid', '')
        
        # Detect Inherit Alpha:
        # Method 1: Check inheritAlpha attribute (older format)
        inherit_alpha_attr = elem.get('inheritAlpha', '0').lower()
        inherit_alpha = inherit_alpha_attr in ('1', 'true')
        
        # Method 2: Check channelflags attribute (Krita 5.x format)
        # channelflags="1110" means Inherit Alpha is enabled
        # (RGB channels inherit=1, Alpha channel independent=0)
        if not inherit_alpha:
            channelflags = elem.get('channelflags', '')
            inherit_alpha = channelflags == '1110'
        
        children = []
        nested_layers = elem.find(f'{ns_prefix}layers')
        if nested_layers is None:
            nested_layers = elem.find('layers')
        
        if nested_layers is not None:
            for child_elem in nested_layers:
                if child_elem.tag in (f'{ns_prefix}layer', 'layer'):
                    child = parse_layer_element(child_elem)
                    if child is not None:
                        children.append(child)
        
        return KritaLayer(
            name=name,
            uuid=uuid,
            inherit_alpha=inherit_alpha,
            node_type=node_type,
            children=children
        )
    
    result = []
    for layer_elem in layers_elem:
        if layer_elem.tag in (f'{ns_prefix}layer', 'layer'):
            layer = parse_layer_element(layer_elem)
            if layer is not None:
                result.append(layer)
    
    return result


def build_layer_path_map(layers: list[KritaLayer], parent_path: str = "") -> dict[str, bool]:
    """
    Build a map from layer path to inherit_alpha status.
    Layer path is constructed as: parent1/parent2/.../layerName
    
    Args:
        layers: List of KritaLayer objects
        parent_path: Path of parent layers
        
    Returns:
        Dictionary mapping layer paths to their inherit_alpha values
    """
    result = {}
    for layer in layers:
        current_path = f"{parent_path}/{layer.name}" if parent_path else layer.name
        result[current_path] = layer.inherit_alpha
        if layer.children:
            result.update(build_layer_path_map(layer.children, current_path))
    return result


def get_psd_layer_path(layer, psd) -> str:
    """
    Get the full path of a PSD layer.
    
    Args:
        layer: PSD layer object
        psd: PSDImage object
        
    Returns:
        Layer path string (e.g., "Group1/Group2/LayerName")
    """
    path_parts = [layer.name]
    current = layer
    
    # Walk up the parent chain
    while hasattr(current, 'parent') and current.parent is not None and current.parent != psd:
        current = current.parent
        if hasattr(current, 'name'):
            path_parts.insert(0, current.name)
    
    return '/'.join(path_parts)


def flatten_psd_layers(psd: PSDImage) -> list:
    """
    Flatten PSD layer hierarchy to a list with path information.
    
    Args:
        psd: PSDImage object
        
    Returns:
        List of (layer, path) tuples
    """
    result = []
    
    def collect_layers(container, parent_path=""):
        for layer in container:
            current_path = f"{parent_path}/{layer.name}" if parent_path else layer.name
            result.append((layer, current_path))
            if hasattr(layer, '__iter__') and layer.is_group():
                collect_layers(layer, current_path)
    
    collect_layers(psd)
    return result


def flatten_kra_layers_simple(layers: list[KritaLayer]) -> list[KritaLayer]:
    """Flatten KRA layer hierarchy to a simple list."""
    result = []
    for layer in layers:
        result.append(layer)
        if layer.children:
            result.extend(flatten_kra_layers_simple(layer.children))
    return result


def apply_clipping_masks(psd_path: str, kra_layers: list[KritaLayer], 
                         dry_run: bool = False, create_backup: bool = True) -> tuple[int, int]:
    """
    Apply clipping mask settings to PSD based on Krita inheritAlpha properties.
    Uses name-based matching with occurrence count for duplicate names.
    
    Args:
        psd_path: Path to the .psd file
        kra_layers: List of KritaLayer objects from .kra file
        dry_run: If True, only print what would be done without modifying
        create_backup: If True, create a backup before modifying
        
    Returns:
        Tuple of (layers_set, layers_cleared) counts
        
    Raises:
        Exception: If PSD file cannot be opened or saved
    """
    # Flatten KRA layers and build name-based map
    # For duplicate names, we track by (name, occurrence_index)
    kra_flat = flatten_kra_layers_simple(kra_layers)
    
    # Build map: name -> list of (index, inherit_alpha)
    kra_name_map = {}
    for layer in kra_flat:
        name = layer.name.strip()
        if name not in kra_name_map:
            kra_name_map[name] = []
        kra_name_map[name].append(layer.inherit_alpha)
    
    try:
        psd = PSDImage.open(psd_path)
    except Exception as e:
        raise Exception(f"Failed to open PSD file: {e}")
    
    # Flatten PSD layers
    psd_layers = flatten_psd_layers(psd)
    
    print(f"\nAnalyzing layers...")
    print(f"KRA layers: {len(kra_flat)}, PSD layers: {len(psd_layers)}")
    print("-" * 60)
    
    set_count = 0
    clear_count = 0
    matched_count = 0
    
    # Track occurrence count for each name in PSD
    psd_name_occurrence = {}
    
    for psd_layer, psd_path_str in psd_layers:
        # Remove null characters and whitespace from PSD layer names
        psd_name = psd_layer.name.replace('\x00', '').strip()
        
        # Get occurrence index for this name
        if psd_name not in psd_name_occurrence:
            psd_name_occurrence[psd_name] = 0
        occurrence_idx = psd_name_occurrence[psd_name]
        psd_name_occurrence[psd_name] += 1
        
        # Try to match with KRA layer
        if psd_name in kra_name_map:
            kra_occurrences = kra_name_map[psd_name]
            if occurrence_idx < len(kra_occurrences):
                should_clip = kra_occurrences[occurrence_idx]
                current_clip = getattr(psd_layer._record, 'clipping', 0) == 1
                matched_count += 1
                
                if should_clip and not current_clip:
                    if not dry_run:
                        psd_layer._record.clipping = 1
                    print(f"  [SET]   '{psd_name}' -> Clipping Mask = True")
                    set_count += 1
                elif not should_clip and current_clip:
                    if not dry_run:
                        psd_layer._record.clipping = 0
                    print(f"  [CLEAR] '{psd_name}' -> Clipping Mask = False")
                    clear_count += 1
    
    unmatched = len(psd_layers) - matched_count
    if unmatched > 0:
        print(f"\n  Note: {unmatched} PSD layer(s) not matched (skipped)")
    
    total_modified = set_count + clear_count
    if total_modified > 0 and not dry_run:
        # Create backup if requested
        if create_backup:
            backup_path = psd_path + '.bak'
            shutil.copy2(psd_path, backup_path)
            print(f"\nBackup created: {backup_path}")
        
        try:
            psd.save(psd_path)
            print(f"Saved: {psd_path}")
        except Exception as e:
            raise Exception(f"Failed to save PSD file: {e}")
    
    return set_count, clear_count


def print_layer_tree(layers: list[KritaLayer], indent: int = 0):
    """Print layer hierarchy for debugging."""
    for layer in layers:
        prefix = "  " * indent
        alpha_mark = " [α]" if layer.inherit_alpha else ""
        print(f"{prefix}- {layer.name} ({layer.node_type}){alpha_mark}")
        if layer.children:
            print_layer_tree(layer.children, indent + 1)


def count_inherit_alpha(layers: list[KritaLayer]) -> int:
    """Count layers with inherit alpha enabled."""
    count = 0
    for layer in layers:
        if layer.inherit_alpha:
            count += 1
        count += count_inherit_alpha(layer.children)
    return count


def main():
    parser = argparse.ArgumentParser(
        description='Convert Krita Alpha Inheritance to PSD Clipping Masks',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python krita_to_psd.py input.kra input.psd
  python krita_to_psd.py input.kra input.psd --dry-run
  python krita_to_psd.py input.kra input.psd --no-backup
        """
    )
    parser.add_argument('kra_file', help='Path to the .kra file')
    parser.add_argument('psd_file', help='Path to the .psd file')
    parser.add_argument('--dry-run', action='store_true', 
                        help='Show what would be done without making changes')
    parser.add_argument('--no-backup', action='store_true',
                        help='Do not create backup before modifying PSD')
    
    args = parser.parse_args()
    
    kra_path = args.kra_file
    psd_path = args.psd_file
    
    # Validate file paths
    if not Path(kra_path).exists():
        print(f"Error: KRA file not found: {kra_path}")
        sys.exit(1)
    
    if not Path(psd_path).exists():
        print(f"Error: PSD file not found: {psd_path}")
        sys.exit(1)
    
    print(f"Reading KRA file: {kra_path}")
    
    try:
        kra_layers = parse_kra_layers(kra_path)
    except (zipfile.BadZipFile, KeyError, ET.ParseError, ValueError) as e:
        print(f"Error reading KRA file: {e}")
        sys.exit(1)
    
    print(f"\nKrita Layer Structure:")
    print("-" * 40)
    print_layer_tree(kra_layers)
    
    alpha_count = count_inherit_alpha(kra_layers)
    print(f"\nFound {alpha_count} layer(s) with Alpha Inheritance enabled")
    
    mode = "[DRY RUN] " if args.dry_run else ""
    print(f"\n{mode}Processing PSD: {psd_path}")
    
    try:
        set_count, clear_count = apply_clipping_masks(
            psd_path, 
            kra_layers, 
            dry_run=args.dry_run,
            create_backup=not args.no_backup
        )
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
    
    verb = "Would modify" if args.dry_run else "Modified"
    print(f"\n{verb}: {set_count} set, {clear_count} cleared")
    
    if args.dry_run and (set_count + clear_count) > 0:
        print("\nRun without --dry-run to apply changes.")


if __name__ == '__main__':
    main()
