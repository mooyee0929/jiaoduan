// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "JiaoduanMenu",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "JiaoduanMenu", targets: ["JiaoduanMenu"]),
    ],
    targets: [
        .executableTarget(
            name: "JiaoduanMenu",
            path: "Sources/JiaoduanMenu",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("UserNotifications"),
            ]
        ),
    ]
)
