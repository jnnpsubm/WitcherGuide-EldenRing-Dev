// Shared software guard for the read-only flag subscription, not a game-engine limit.
// Readers still reject oversized requests and return unknown for missing storage.
internal static class DetectionLimits { public const int MaxBatch=8192; }
