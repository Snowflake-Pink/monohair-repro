// SPDX-License-Identifier: MIT
import Foundation
import ModelIO

guard CommandLine.arguments.count==3 else { fatalError("Usage: export_obj INPUT.usdz OUTPUT.obj") }
let source=URL(fileURLWithPath:CommandLine.arguments[1])
let destination=URL(fileURLWithPath:CommandLine.arguments[2])
let asset=MDLAsset(url:source)
asset.loadTextures()
print("Asset roots",asset.count)
let meshes=asset.childObjects(of:MDLMesh.self) as! [MDLMesh]
for mesh in meshes { print("Mesh",mesh.name,"vertices",mesh.vertexCount,"submeshes",mesh.submeshes?.count ?? 0) }
guard !meshes.isEmpty else { fatalError("No mesh in USDZ") }
try asset.export(to:destination)
print("Exported",destination.path)
