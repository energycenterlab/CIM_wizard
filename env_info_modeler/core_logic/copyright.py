import os
from pygltflib import GLTF2, Asset

# Set up the file paths accurately using os.path and expanduser for '~'
base_dir = os.path.expanduser("~/Desktop/ali/CIM_wizard/env_info_modeler/core_logic/landmarks")
input_file = os.path.join(base_dir, "mesh.glb")
output_file = os.path.join(base_dir, "porta_nuova.glb") # You can change this to match input_file if you want to overwrite it directly

def update_glb_metadata(input_path, output_path, new_copyright, new_generator):
    # Load the GLB file
    gltf = GLTF2().load(input_path)
    
    # Ensure the asset object exists in the glTF metadata header
    if gltf.asset is None:
        gltf.asset = Asset()
        
    # Overwrite copyright and generator fields
    gltf.asset.copyright = new_copyright
    gltf.asset.generator = new_generator
    
    # Save the modified file
    gltf.save(output_path)
    print(f"Successfully updated metadata for: {output_path}")
    print(f" -> Copyright: {new_copyright}")
    print(f" -> Generator: {new_generator}")

if __name__ == "__main__":
    update_glb_metadata(input_file, output_file, "EC@polito.it", "EC")