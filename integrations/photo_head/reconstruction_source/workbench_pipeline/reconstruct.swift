// SPDX-License-Identifier: MIT
// Local, measured-image photogrammetry. Not COLMAP's CUDA PatchMatch.
import Foundation
import RealityKit
import CoreImage
import CoreVideo
import ModelIO

func log(_ text: String) {
    print(ISO8601DateFormatter().string(from: Date()), text)
    fflush(stdout)
}

func emitEvent(_ value: [String: Any]) {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
    print("HEAD_EVENT " + String(data: data, encoding: .utf8)!)
    fflush(stdout)
}

@main
struct Reconstruct {
    static func main() async throws {
        let args=CommandLine.arguments
        if args.count == 2 && args[1] == "--check" {
            print(PhotogrammetrySession.isSupported ? "supported" : "unsupported")
            return
        }
        guard args.count>=3 else { fatalError("Usage: reconstruct_apple DATA_DIR OUTPUT_DIR [limit]") }
        guard PhotogrammetrySession.isSupported else { fatalError("Photogrammetry is unsupported on this Mac") }
        let base=URL(fileURLWithPath:args[1],isDirectory:true)
        let output=URL(fileURLWithPath:args[2],isDirectory:true)
        try FileManager.default.createDirectory(at:output,withIntermediateDirectories:true)
        let list=try JSONSerialization.jsonObject(with:Data(contentsOf:base.appendingPathComponent("masked_frames.json"))) as! [[String:Any]]
        let limit=args.count>3 ? Int(args[3])! : list.count
        let selected=list.enumerated().filter { $0.offset % max(1,list.count/limit)==0 }.prefix(limit).map{$0.element}
        let context=CIContext(options:[.cacheIntermediates:false])
        // Masked samples preserve original image dimensions and camera rays.
        let samples=try selected.enumerated().map { index,record -> PhotogrammetrySample in
            let name=record["name"] as! String
            let loaded=try PhotogrammetrySample(contentsOf:base.appendingPathComponent("images/"+name))
            var sample=PhotogrammetrySample(id:index+1,image:loaded.image)
            sample.metadata=loaded.metadata
            let image=CIImage(contentsOf:base.appendingPathComponent("object_masks/"+name+".png"))!
            var buffer: CVPixelBuffer?
            let status=CVPixelBufferCreate(kCFAllocatorDefault,Int(image.extent.width),Int(image.extent.height),
                kCVPixelFormatType_OneComponent8,[kCVPixelBufferIOSurfacePropertiesKey:[:]] as CFDictionary,&buffer)
            guard status==kCVReturnSuccess,let mask=buffer else { fatalError("Mask buffer allocation failed") }
            context.render(image,to:mask,bounds:image.extent,colorSpace:CGColorSpaceCreateDeviceGray())
            sample.objectMask=mask
            return sample
        }
        log("Loaded \(samples.count) head-masked video frames")
        let sources=selected.enumerated().map { index,record -> [String:Any] in
            ["id":index+1,"name":record["name"]!,"video":record["video"]!,"time_seconds":record["time_seconds"]!]
        }
        try JSONSerialization.data(withJSONObject:sources,options:[.prettyPrinted,.sortedKeys])
            .write(to:output.appendingPathComponent("sample_sources.json"))
        var config=PhotogrammetrySession.Configuration()
        config.sampleOrdering = .unordered
        config.featureSensitivity = .high
        config.isObjectMaskingEnabled = false // Explicit head masks supplied above.
        config.checkpointDirectory=output.appendingPathComponent("checkpoints",isDirectory:true)
        config.customDetailSpecification.maximumPolygonCount=args.count>4 ? UInt(args[4])! : 120000
        config.customDetailSpecification.maximumTextureDimension = .fourK
        config.customDetailSpecification.outputTextureMaps = [.diffuseColor,.normal]
        config.customDetailSpecification.textureFormat = .png
        let session=try PhotogrammetrySession(input:samples,configuration:config)
        let usdz=output.appendingPathComponent("head.usdz")
        let requests:[PhotogrammetrySession.Request]=[
            .modelFile(url:usdz,detail:.custom), .poses]
        var progress:[String:Int]=[:]
        var failed = false
        var poseRecords:[[String:Any]]=[]
        try session.process(requests:requests)
        for try await event in session.outputs {
            switch event {
            case .requestProgress(let request,let fraction):
                let key=String(describing:request);let bucket=Int(fraction*20)
                if progress[key] != bucket {
                    progress[key]=bucket
                    emitEvent(["stage":"reconstruct", "progress":fraction, "message":"正在从真实多视角画面重建头部", "request":key])
                }
            case .requestProgressInfo(_,let info):
                if let stage=info.processingStage {
                    emitEvent(["stage":"reconstruct", "engine_stage":String(describing:stage), "message":"摄影测量：\(stage)"])
                }
            case .requestComplete(_,let result):
                switch result {
                case .modelFile(let url):log("Model exported: \(url.path)")
                case .poses(let poses):
                    log("Registered poses: \(poses.posesBySample.count)/\(samples.count)")
                    for (id,pose) in poses.posesBySample {
                        let t=pose.translation;let q=pose.rotation.vector
                        poseRecords.append(["id":id,"translation":[t.x,t.y,t.z],"quaternion_xyzw":[q.x,q.y,q.z,q.w],
                            "source":poses.urlsBySample[id]?.path ?? ""])
                    }
                default: break
                }
            case .requestError(let request,let error):
                failed = true
                emitEvent(["stage":"reconstruct", "message":"重建请求错误：\(request)：\(error)"])
            case .invalidSample(let id,let reason):log("Invalid sample \(id): \(reason)")
            case .skippedSample(let id):log("Skipped sample \(id)")
            case .processingComplete:
                log("Processing complete")
                try JSONSerialization.data(withJSONObject:poseRecords,options:[.prettyPrinted,.sortedKeys])
                    .write(to:output.appendingPathComponent("poses.json"))
                guard !failed else { throw NSError(domain:"HeadReconstruction",code:1,userInfo:[NSLocalizedDescriptionKey:"Photogrammetry request failed"]) }
                guard poseRecords.count >= max(15,samples.count/2) else { throw NSError(domain:"HeadReconstruction",code:2,userInfo:[NSLocalizedDescriptionKey:"Insufficient registered views"]) }
                guard FileManager.default.fileExists(atPath:usdz.path) else { fatalError("No USDZ model exported") }
                return
            case .processingCancelled: fatalError("Processing cancelled")
            default: log("Event: \(event)")
            }
        }
    }
}
