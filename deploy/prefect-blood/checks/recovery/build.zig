const std = @import("std");
pub fn build(b: *std.Build) void {
    const target = b.standardTargetOptions(.{});
    const optimize = b.standardOptimizeOption(.{});
    const h = b.dependency("hegel", .{ .target = target, .optimize = optimize });
    const root = b.createModule(.{ .root_source_file = b.path("recovery.zig"), .target = target, .optimize = optimize });
    root.addImport("hegel", h.module("hegel"));
    b.installArtifact(b.addExecutable(.{ .name = "recovery", .root_module = root }));
}
