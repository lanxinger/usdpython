#!/usr/bin/env python3
"""
Unified USD Tool - A centralized command-line interface for all USD operations.
Combines functionality from usdzconvert, validation tools, and support scripts.
"""

import argparse
import sys
import os
import subprocess
import shutil
import tempfile
import zipfile
from pathlib import Path
import importlib.util

# Add paths for imports
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR / 'usdzconvert'))
sys.path.insert(0, str(BASE_DIR / 'USD-Support-Scripts'))
sys.path.insert(0, str(BASE_DIR / 'USD' / 'lib' / 'python'))


def load_module(name, path):
    """Dynamically load a Python module from a file path."""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec and spec.loader:
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    return None


class USDTool:
    """Centralized USD tool combining all functionality."""
    
    def __init__(self):
        self.base_dir = BASE_DIR
        self.usdzconvert_dir = self.base_dir / 'usdzconvert'
        self.support_scripts_dir = self.base_dir / 'USD-Support-Scripts'
        
    def convert(self, args):
        """Convert 3D files to USDZ format."""
        # Prefer auto-detection of textures for OBJ (no implicit -useObjMtl)
        # Users can still pass -useObjMtl explicitly if they want the MTL materials.
        cmd = [sys.executable, str(self.usdzconvert_dir / 'usdzconvert')]

        # Ensure a default scale if not provided by caller
        remaining = list(args.remaining)
        if '-metersPerUnit' not in remaining:
            remaining.extend(['-metersPerUnit', '1'])

        cmd.extend(remaining)
        # Downgrade ARKit compliance failures to warnings by default
        env = os.environ.copy()
        env.setdefault('USDZCHECK_WARN_ONLY', '1')
        return subprocess.call(cmd, env=env)
    
    def validate(self, args):
        """Validate USDZ files for AR compatibility."""
        # Always use wrapper for better error handling and AVIF support
        wrapper = self.base_dir / 'usdARKitChecker_wrapper.py'
        if wrapper.exists():
            cmd = [sys.executable, str(wrapper)] + args.remaining
        else:
            cmd = [sys.executable, str(self.usdzconvert_dir / 'usdARKitChecker')] + args.remaining
        try:
            return subprocess.call(cmd)
        except Exception as e:
            print(f"Validation error (possibly due to missing shader resources): {e}")
            return 1
    
    def condition(self, args):
        """Condition USD files for compatibility (fix double-sided, subdivision, etc.)."""
        # Import and run usd_conditioner
        conditioner = load_module('usd_conditioner', 
                                 self.support_scripts_dir / 'usd_conditioner.py')
        if conditioner:
            sys.argv = ['usd_conditioner.py'] + args.remaining
            result = conditioner.main()
            return result if result is not None else 0
        else:
            print("Error: Could not load usd_conditioner module")
            return 1
    
    def combine_variants(self, args):
        """Combine multiple USD files into variants."""
        # Import and run variant_combiner
        combiner = load_module('variant_combiner',
                              self.support_scripts_dir / 'variant_combiner.py')
        if combiner:
            sys.argv = ['variant_combiner.py'] + args.remaining
            result = combiner.main()
            return result if result is not None else 0
        else:
            print("Error: Could not load variant_combiner module")
            return 1
    
    def fix_opacity(self, args):
        """Fix opacity issues in USDZ files."""
        cmd = [sys.executable, str(self.usdzconvert_dir / 'fixOpacity')] + args.remaining
        return subprocess.call(cmd)
    
    def create_asset_library(self, args):
        """Create asset library from multiple USDZ files."""
        cmd = [sys.executable, str(self.usdzconvert_dir / 'usdzcreateassetlib')] + args.remaining
        return subprocess.call(cmd)
    
    def import_audio(self, args):
        """Import audio into USDZ files."""
        cmd = [sys.executable, str(self.usdzconvert_dir / 'usdzaudioimport')] + args.remaining
        return subprocess.call(cmd)
    
    def batch_convert(self, args):
        """Batch convert multiple files."""
        input_dir = Path(args.input_dir)
        output_dir = Path(args.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # Supported extensions
        extensions = {'.obj', '.gltf', '.glb', '.fbx', '.abc', '.usda', '.usdc', '.usd'}
        
        files = []
        if args.recursive:
            for ext in extensions:
                files.extend(input_dir.rglob(f'*{ext}'))
        else:
            for ext in extensions:
                files.extend(input_dir.glob(f'*{ext}'))
        
        if not files:
            print(f"No supported files found in {input_dir}")
            return 1
        
        print(f"Found {len(files)} files to convert")
        
        failed = []
        for i, file in enumerate(files, 1):
            relative = file.relative_to(input_dir)
            output_file = output_dir / relative.with_suffix('.usdz')
            output_file.parent.mkdir(parents=True, exist_ok=True)
            
            print(f"[{i}/{len(files)}] Converting {relative}...")
            
            cmd = [sys.executable, str(self.usdzconvert_dir / 'usdzconvert')]
            
            # Auto-add -useObjMtl for OBJ files in batch conversion
            if file.suffix.lower() == '.obj':
                cmd.append('-useObjMtl')
            
            cmd.extend([str(file), str(output_file)])
            
            # Add iOS12 flag if requested
            if args.ios12:
                cmd.append('-iOS12')
            
            # Add verbose flag if requested
            if args.verbose:
                cmd.append('-v')
            
            result = subprocess.call(cmd)
            if result != 0:
                failed.append(relative)
                print(f"  Failed to convert {relative}")
        
        if failed:
            print(f"\nConversion complete with {len(failed)} failures:")
            for f in failed:
                print(f"  - {f}")
            return 1
        else:
            print(f"\nSuccessfully converted all {len(files)} files")
            return 0
    
    @staticmethod
    def _check_package(package):
        """Check the container and composed root before publishing any output."""
        from pxr import Sdf, Usd, UsdUtils

        with zipfile.ZipFile(package) as archive:
            members = archive.infolist()
            if not members or Path(members[0].filename).suffix.lower() not in {'.usd', '.usda', '.usdc'}:
                raise ValueError("The first USDZ member must be a USD layer")
            if any(member.compress_type != zipfile.ZIP_STORED for member in members):
                raise ValueError("USDZ members must be stored uncompressed")
            bad_member = archive.testzip()
            if bad_member:
                raise ValueError(f"Corrupt USDZ member: {bad_member}")

        zip_api = Sdf.ZipFile if hasattr(Sdf, "ZipFile") else Usd.ZipFile
        archive = zip_api.Open(str(package))
        if not archive or any(archive.GetFileInfo(name).dataOffset % 64
                              for name in archive.GetFileNames()):
            raise ValueError("Invalid USDZ or misaligned package members")
        if not Usd.Stage.Open(str(package)):
            raise ValueError("Could not open the USDZ root layer")
        _, _, missing = UsdUtils.ComputeAllDependencies(str(package))
        if missing:
            raise ValueError(f"Unresolved USDZ dependencies: {missing}")

    def _stage_package(self, source, package, ios12):
        """Write only inside this invocation's private staging directory."""
        extension = source.suffix.lower()
        if extension == '.usdz':
            shutil.copyfile(source, package)
        elif extension in {'.usd', '.usda', '.usdc'}:
            from pxr import Sdf, UsdUtils

            create_package = (UsdUtils.CreateNewARKitUsdzPackage if ios12
                              else UsdUtils.CreateNewUsdzPackage)
            if not create_package(Sdf.AssetPath(str(source)), str(package)):
                raise ValueError("USD packaging failed")
        else:
            cmd = [sys.executable, str(self.usdzconvert_dir / 'usdzconvert')]
            if extension == '.obj':
                cmd.append('-useObjMtl')
            cmd.extend([str(source), str(package)])
            if ios12:
                cmd.append('-iOS12')
            subprocess.run(cmd, check=True)

    def pipeline(self, args):
        """Build and verify a USDZ, then atomically replace the requested destination."""
        try:
            source = Path(args.input).resolve(strict=True)
            output = Path(args.output).absolute()
            if output.suffix.lower() != '.usdz':
                raise ValueError("The output must be a .usdz file")
            if output.exists() and output.samefile(source):
                raise ValueError("Choose an output different from the source file")

            with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
                package = Path(scratch) / 'converted.usdz'
                self._stage_package(source, package, args.ios12)
                self._check_package(package)

                if args.condition:
                    conditioned = Path(scratch) / 'conditioned.usdz'
                    cmd = [sys.executable, str(self.support_scripts_dir / 'usd_conditioner.py'),
                           str(package), '-o', str(conditioned)]
                    if args.doublesided:
                        cmd.extend(['-d', args.doublesided])
                    if args.subdivision:
                        cmd.extend(['-s', args.subdivision])
                    subprocess.run(cmd, check=True)
                    package = conditioned
                    self._check_package(package)

                if args.validate and self.validate(argparse.Namespace(remaining=[str(package)])):
                    raise ValueError("ARKit validation failed")

                os.replace(package, output)
            print(f"Pipeline complete: {output}")
            return 0
        except Exception as error:
            print(f"Pipeline failed: {error}", file=sys.stderr)
            return 1


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description='Unified USD Tool - All USD operations in one place',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Convert a file to USDZ
  %(prog)s convert model.obj model.usdz
  
  # Validate a USDZ file
  %(prog)s validate model.usdz
  
  # Condition a USD file for compatibility
  %(prog)s condition input.usdz -o output.usdz
  
  # Combine multiple files as variants
  %(prog)s variants -m red.usdz blue.usdz -o combined.usdz
  
  # Batch convert directory
  %(prog)s batch input_dir/ output_dir/ --recursive
  
  # Run full pipeline
  %(prog)s pipeline model.obj final.usdz --condition --validate
        """
    )
    
    subparsers = parser.add_subparsers(dest='command', help='Commands')
    
    # Convert command
    convert_parser = subparsers.add_parser('convert', 
                                          help='Convert 3D files to USDZ')
    convert_parser.add_argument('remaining', nargs=argparse.REMAINDER,
                               help='Arguments to pass to usdzconvert')
    
    # Validate command
    validate_parser = subparsers.add_parser('validate',
                                           help='Validate USDZ for AR')
    validate_parser.add_argument('remaining', nargs=argparse.REMAINDER,
                                help='Arguments to pass to usdARKitChecker')
    
    # Condition command
    condition_parser = subparsers.add_parser('condition',
                                            help='Fix USD compatibility issues')
    condition_parser.add_argument('remaining', nargs=argparse.REMAINDER,
                                 help='Arguments to pass to usd_conditioner')
    
    # Variants command
    variants_parser = subparsers.add_parser('variants',
                                           help='Combine files as variants')
    variants_parser.add_argument('remaining', nargs=argparse.REMAINDER,
                                help='Arguments to pass to variant_combiner')
    
    # Fix opacity command
    opacity_parser = subparsers.add_parser('opacity',
                                          help='Fix opacity issues')
    opacity_parser.add_argument('remaining', nargs=argparse.REMAINDER,
                               help='Arguments to pass to fixOpacity')
    
    # Asset library command
    assetlib_parser = subparsers.add_parser('assetlib',
                                           help='Create asset library')
    assetlib_parser.add_argument('remaining', nargs=argparse.REMAINDER,
                                help='Arguments to pass to usdzcreateassetlib')
    
    # Audio import command
    audio_parser = subparsers.add_parser('audio',
                                        help='Import audio into USDZ')
    audio_parser.add_argument('remaining', nargs=argparse.REMAINDER,
                             help='Arguments to pass to usdzaudioimport')
    
    # Batch convert command
    batch_parser = subparsers.add_parser('batch',
                                        help='Batch convert directory')
    batch_parser.add_argument('input_dir', help='Input directory')
    batch_parser.add_argument('output_dir', help='Output directory')
    batch_parser.add_argument('-r', '--recursive', action='store_true',
                             help='Process subdirectories')
    batch_parser.add_argument('--ios12', action='store_true',
                             help='iOS 12 compatibility mode')
    batch_parser.add_argument('-v', '--verbose', action='store_true',
                             help='Verbose output')
    
    # Pipeline command
    pipeline_parser = subparsers.add_parser('pipeline',
                                           help='Run full processing pipeline')
    pipeline_parser.add_argument('input', help='Input file')
    pipeline_parser.add_argument('output', help='Output USDZ file')
    pipeline_parser.add_argument('--condition', action='store_true',
                                help='Apply conditioning fixes')
    pipeline_parser.add_argument('--validate', action='store_true',
                                help='Validate output')
    pipeline_parser.add_argument('--ios12', action='store_true',
                                help='iOS 12 compatibility')
    pipeline_parser.add_argument('-d', '--doublesided', 
                                choices=['auto', 'off', 'skip'],
                                help='Double-sided mode for conditioning')
    pipeline_parser.add_argument('-s', '--subdivision',
                                choices=['auto', 'off', 'skip'],
                                help='Subdivision mode for conditioning')
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        return 0
    
    tool = USDTool()
    
    # Map commands to methods
    commands = {
        'convert': tool.convert,
        'validate': tool.validate,
        'condition': tool.condition,
        'variants': tool.combine_variants,
        'opacity': tool.fix_opacity,
        'assetlib': tool.create_asset_library,
        'audio': tool.import_audio,
        'batch': tool.batch_convert,
        'pipeline': tool.pipeline,
    }
    
    if args.command in commands:
        return commands[args.command](args)
    else:
        print(f"Unknown command: {args.command}")
        return 1


if __name__ == '__main__':
    sys.exit(main())
