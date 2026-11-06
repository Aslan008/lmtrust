// Models.cs — JSON-serializable DTOs for lmtrust-csharp tool output.
//
// All property names use PascalCase in C# but are serialized as camelCase
// via JsonSerializerOptions.PropertyNamingPolicy = CamelCase.

namespace LmtrustCsharp;

/// <summary>Extracted method/function signature.</summary>
public record FunctionInfoDto(
    string   Name,
    string[] Params,
    bool     IsMethod,
    string   ClassName,
    int      Lineno,
    bool     IsAsync
);

/// <summary>A single [Lmtrust(Layer=..., Direction=...)] marker.</summary>
public record MarkerDto(
    string Layer,
    string Direction
);

/// <summary>Syntax validation result.</summary>
public record ValidationResultDto(
    bool     Valid,
    string[] Errors
);

/// <summary>Test count result.</summary>
public record CountResultDto(
    int Count
);

/// <summary>A single coverage item from parsing a test file.</summary>
public record CoverageItemDto(
    string   Name,
    string   ClassName,
    string   Layer,
    string   Direction,
    string   Source,
    int      Lineno,
    string[] TargetFunctions
);