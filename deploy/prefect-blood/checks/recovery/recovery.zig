const std = @import("std");
const hegel = @import("hegel");
const State = struct {
    type: []const u8,
    state_details: struct { transition_id: []const u8 },
    fn make(kind: []const u8, marker: []const u8) State {
        return .{ .type = kind, .state_details = .{ .transition_id = marker } };
    }
};
const Phase = enum(u8) { proposed, pending, submitting, running, retry, finished };
fn property(io: std.Io, c: *hegel.TestCase) !void {
    const phase: Phase = @fromBackingInt(@intCast(try c.int(u8, 0, 5)));
    const competing = try c.boolean();
    const cancel = try c.boolean();
    const lost = try c.boolean();
    const previous = try c.int(u8, 0, 12);
    const admitted = phase != .proposed;
    const ours = admitted and !competing;
    const started = @backingInt(phase) >= @backingInt(Phase.running);
    const closed = phase == .retry or phase == .finished;
    const accepted = ours and !(lost and phase == .pending);
    const cancelling = cancel and admitted and !closed;
    c.note("before={d} phase={s} competitor={} cancel={} persisted={}", .{ previous, @tagName(phase), competing, cancel, accepted });
    if (ours and !accepted and cancelling) c.event("interrupted admission during cancellation");
    if (competing and admitted) c.event("other owner");
    if (ours and started and !closed) c.event("running restart");
    if (closed) c.event("closed or retried");
    var hist: [6]State = undefined;
    hist[0] = State.make("SCHEDULED", "initial");
    var n: usize = 1;
    if (admitted) {
        hist[n] = State.make("PENDING", if (ours) "ours" else "other");
        n += 1;
    }
    if (admitted and phase != .pending) {
        hist[n] = State.make("PENDING", if (ours) "sub" else "other-sub");
        n += 1;
    }
    if (started) {
        hist[n] = State.make("RUNNING", "engine");
        n += 1;
    }
    if (cancelling) {
        hist[n] = State.make("CANCELLING", "user");
        n += 1;
    }
    if (closed) {
        hist[n] = State.make(if (phase == .retry) "SCHEDULED" else "COMPLETED", "later");
        n += 1;
    }
    var arena = std.heap.ArenaAllocator.init(std.heap.page_allocator);
    defer arena.deinit();
    const a = arena.allocator();
    const encode = std.json.Stringify.valueAlloc;
    const receipt = try encode(a, .{ .id = "00000000-0000-4000-8000-000000000000", .pending = "ours", .submitting = "sub", .previous_runs = previous, .accepted = accepted }, .{});
    const run = try encode(a, .{ .state_type = hist[n - 1].type, .state = hist[n - 1], .run_count = previous + @as(u8, @intFromBool(started)) }, .{});
    const history = try encode(a, hist[0..n], .{});
    const result = try std.process.run(a, io, .{ .argv = &.{ "./probe", receipt, run, history } });
    if (result.term != .exited or result.term.exited != 0) {
        std.debug.print("{s}", .{result.stderr});
        return error.HarnessFailed;
    }
    const expected: []const u8 = if (!ours or closed) "" else if (cancelling) "CANCELLED\n" else "CRASHED\n";
    if (!std.mem.eql(u8, expected, result.stdout)) {
        c.note("expected {s} got {s}", .{ expected, result.stdout });
        return c.fail("restart must settle our claim exactly once and leave other runs alone");
    }
}
pub fn main(init: std.process.Init) !void {
    try hegel.run(.{ .key = "blood.recovery", .test_cases = 300, .statistics = true }, init.io, property);
}
