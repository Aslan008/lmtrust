// Analyzers.cs — Roslyn-based C# source analysis for LMTrust.
//
// All methods use CSharpSyntaxTree.ParseText() which gives 100% accurate
// syntax tree parsing — no regex, no heuristics for structural analysis.

using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace LmtrustCsharp;

static class Analyzers
{
    // ── Class-to-layer and method-to-direction maps (shared with Python) ───────

    private static readonly Dictionary<string, string> ClassToLayer = new()
    {
        {"TestSmoke", "L0"},
        {"TestContract", "L1"},
        {"TestCoordinates", "L1"},
        {"TestEdgeCases", "L2"},
        {"TestProperties", "L3"},
        {"TestAdversarial", "L4"},
        {"TestFallback", "L4b"},
        {"TestState", "L5"},
        {"TestIntegration", "L6"},
        {"TestLayerConsistency", "L6"},
        {"TestCompositional", "L7"},
        {"TestTemporal", "L8"},
        {"TestNegativeSpace", "L9"},
    };

    private static readonly (string Substring, string Direction)[] NameToDirection =
    [
        ("nan", "D1"), ("inf", "D1"), ("overflow", "D1"), ("float", "D1"),
        ("numeric", "D1"), ("math", "D1"),
        ("state", "D2"), ("transition", "D2"), ("dead", "D2"), ("alive", "D2"),
        ("lifecycle", "D2"),
        ("corrupt", "D3"), ("serial", "D3"), ("loss", "D3"), ("consistency", "D3"),
        ("data", "D3"),
        ("error", "D4"), ("raise", "D4"), ("exception", "D4"), ("fallback", "D4"),
        ("swallow", "D4"),
        ("leak", "D5"), ("resource", "D5"), ("cleanup", "D5"), ("exhaust", "D5"),
        ("race", "D6"), ("concurrent", "D6"), ("thread", "D6"), ("async", "D6"),
        ("parallel", "D6"),
        ("compos", "D7"), ("chain", "D7"), ("sequence", "D7"),
        ("time", "D8"), ("temporal", "D8"), ("clock", "D8"), ("order", "D8"),
        ("negative", "D9"), ("missing", "D9"), ("absence", "D9"), ("empty", "D9"),
        ("null", "D9"), ("void", "D9"),
    ];

    // C# builtins / framework names to filter from target_functions
    private static readonly HashSet<string> CsharpBuiltins = new()
    {
        "Assert", "Throws", "ThrowsAsync", "Equal", "NotEqual", "True", "False",
        "Null", "NotNull", "Same", "NotSame", "Contains", "DoesNotContain",
        "StartsWith", "EndsWith", "Matches", "DoesNotMatch",
        "InRange", "NotInRange", "StrictEqual",
        "IsType", "IsNotType", "IsAssignableFrom", "IsNotAssignableFrom",
        "Collection", "Empty", "NotEmpty", "Single", "All",
        "WriteLine", "Write", "Format", "Console",
        "String", "Int32", "Int64", "Double", "Float", "Boolean", "Object",
        "Task", "Action", "Func", "List", "Dictionary", "Array", "Enumerable",
        "Dispose", "GetHashCode", "GetType", "ToString", "Equals", "ReferenceEquals",
        "Setup", "TearDown", "Test", "Fact", "Theory", "InlineData", "ClassData",
        "MemberData", "Skip", "nameof", "typeof", "default", "var", "new",
        "await", "return", "if", "else", "for", "foreach", "while", "switch",
        "try", "catch", "finally", "throw", "using", "lock",
    };

    // ── Public analyzer methods ────────────────────────────────────────────────

    /// <summary>Extract all method declarations from C# source.</summary>
    public static FunctionInfoDto[] ExtractFunctions(string source)
    {
        var root = ParseRoot(source);
        return root.DescendantNodes()
            .OfType<MethodDeclarationSyntax>()
            .Select(ToFunctionInfo)
            .ToArray();
    }

    /// <summary>Count test methods ([Fact]/[Theory]/[Test] or Test_*/Should_*).</summary>
    public static int CountTests(string source)
    {
        var root = ParseRoot(source);
        return root.DescendantNodes()
            .OfType<MethodDeclarationSyntax>()
            .Count(IsTestMethod);
    }

    /// <summary>Extract all [Lmtrust(Layer=..., Direction=...)] markers.</summary>
    public static MarkerDto[] ExtractMarkers(string source)
    {
        var root = ParseRoot(source);
        var markers = new List<MarkerDto>();

        foreach (var attr in root.DescendantNodes().OfType<AttributeSyntax>())
        {
            if (!attr.Name.ToString().Equals("Lmtrust", StringComparison.OrdinalIgnoreCase))
                continue;

            string? layer = null, direction = null;
            if (attr.ArgumentList != null)
            {
                foreach (var arg in attr.ArgumentList.Arguments)
                {
                    if (arg.NameEquals == null) continue;
                    var argName = arg.NameEquals.Name.ToString();
                    var argValue = arg.Expression.ToString().Trim('"');
                    if (argName.Equals("Layer", StringComparison.OrdinalIgnoreCase))
                        layer = argValue;
                    else if (argName.Equals("Direction", StringComparison.OrdinalIgnoreCase))
                        direction = argValue;
                }
            }

            if (layer != null && direction != null)
                markers.Add(new MarkerDto(layer, direction));
        }

        return markers.ToArray();
    }

    /// <summary>Validate C# syntax — returns errors from Roslyn parser.</summary>
    public static ValidationResultDto ValidateSyntax(string source)
    {
        if (string.IsNullOrWhiteSpace(source))
            return new ValidationResultDto(false, new[] { "Empty source" });

        var tree = CSharpSyntaxTree.ParseText(source);
        var root = tree.GetRoot();

        var errors = tree.GetDiagnostics()
            .Where(d => d.Severity == DiagnosticSeverity.Error)
            .Select(d => d.ToString())
            .ToList();

        // Must contain at least one class or method declaration
        bool hasClassOrMethod = root.DescendantNodes()
            .Any(n => n is ClassDeclarationSyntax or MethodDeclarationSyntax);
        if (!hasClassOrMethod)
            errors.Add("No class or method declaration found");

        return new ValidationResultDto(errors.Count == 0, errors.ToArray());
    }

    /// <summary>Heuristically detect which test layers are relevant for source.</summary>
    public static string[] AutoDetectLayers(string source)
    {
        var root = ParseRoot(source);
        var layers = new List<string> { "L0", "L1" };

        // Stateful classes (fields or properties)
        bool hasState = root.DescendantNodes()
            .Any(n => n is FieldDeclarationSyntax or PropertyDeclarationSyntax);
        if (hasState)
            layers.AddRange(new[] { "L5", "L4b" });

        // File I/O patterns
        bool hasFileIo = root.DescendantNodes()
            .OfType<InvocationExpressionSyntax>()
            .Any(IsFileIoCall);
        if (hasFileIo)
            layers.AddRange(new[] { "L6", "L4b" });

        // Any method declaration
        bool hasMethods = root.DescendantNodes().Any(n => n is MethodDeclarationSyntax);
        if (hasMethods)
            layers.AddRange(new[] { "L2", "L3", "L4" });

        // Async methods
        bool hasAsync = root.DescendantNodes()
            .OfType<MethodDeclarationSyntax>()
            .Any(m => m.Modifiers.Any(SyntaxKind.AsyncKeyword));
        if (hasAsync)
            layers.Add("D6");

        return layers.Distinct().ToArray();
    }

    /// <summary>List all method names qualified as Class.Method.</summary>
    public static string[] AllFunctionNames(string source)
    {
        var root = ParseRoot(source);
        return root.DescendantNodes()
            .OfType<MethodDeclarationSyntax>()
            .Select(m => QualifyName(m.Parent as ClassDeclarationSyntax, m.Identifier.ValueText))
            .ToArray();
    }

    /// <summary>Find methods containing any of the given line numbers.</summary>
    public static string[] FunctionsContainingLines(string source, int[] lineNumbers)
    {
        var root = ParseRoot(source);
        var lineSet = new HashSet<int>(lineNumbers);
        var found = new HashSet<string>();

        foreach (var m in root.DescendantNodes().OfType<MethodDeclarationSyntax>())
        {
            var span = m.GetLocation().GetMappedLineSpan();
            int startLine = span.StartLinePosition.Line + 1;
            int endLine   = span.EndLinePosition.Line + 1;

            if (lineSet.Any(ln => startLine <= ln && ln <= endLine))
            {
                found.Add(QualifyName(m.Parent as ClassDeclarationSyntax, m.Identifier.ValueText));
            }
        }

        return found.OrderBy(s => s).ToArray();
    }

    /// <summary>Parse a C# test file and extract coverage items.</summary>
    public static CoverageItemDto[] ParseCoverage(string source)
    {
        var root = ParseRoot(source);
        var items = new List<CoverageItemDto>();

        foreach (var m in root.DescendantNodes().OfType<MethodDeclarationSyntax>())
        {
            if (!IsTestMethod(m)) continue;

            var className = (m.Parent as ClassDeclarationSyntax)?.Identifier.ValueText ?? "";
            var methodName = m.Identifier.ValueText;
            int lineno = m.GetLocation().GetMappedLineSpan().StartLinePosition.Line + 1;

            // Check for [Lmtrust] marker
            string? layer = null, direction = null;
            string sourceType = "inferred";

            foreach (var attrList in m.AttributeLists)
            {
                foreach (var attr in attrList.Attributes)
                {
                    if (!attr.Name.ToString().Equals("Lmtrust", StringComparison.OrdinalIgnoreCase))
                        continue;

                    if (attr.ArgumentList != null)
                    {
                        foreach (var arg in attr.ArgumentList.Arguments)
                        {
                            if (arg.NameEquals == null) continue;
                            var argName = arg.NameEquals.Name.ToString();
                            var argValue = arg.Expression.ToString().Trim('"');
                            if (argName.Equals("Layer", StringComparison.OrdinalIgnoreCase))
                                layer = argValue;
                            else if (argName.Equals("Direction", StringComparison.OrdinalIgnoreCase))
                                direction = argValue;
                        }
                        sourceType = "marker";
                    }
                }
            }

            // Infer layer from class name if no marker
            if (layer == null)
            {
                layer = InferLayer(className);
                if (layer == null) continue; // Can't classify without a layer
            }

            // Infer direction from method name if no marker
            direction ??= InferDirection(methodName);

            // Extract target functions from method body
            var targetFunctions = ExtractTargetFunctions(m);

            items.Add(new CoverageItemDto(
                methodName, className, layer, direction,
                sourceType, lineno, targetFunctions));
        }

        return items.ToArray();
    }

    // ── Private helpers ────────────────────────────────────────────────────────

    private static SyntaxNode ParseRoot(string source) =>
        CSharpSyntaxTree.ParseText(source).GetRoot();

    private static FunctionInfoDto ToFunctionInfo(MethodDeclarationSyntax m)
    {
        var className = (m.Parent as ClassDeclarationSyntax)?.Identifier.ValueText ?? "";
        return new FunctionInfoDto(
            Name:      m.Identifier.ValueText,
            Params:    m.ParameterList.Parameters
                          .Select(p => p.Identifier.ValueText)
                          .ToArray(),
            IsMethod:  m.Parent is ClassDeclarationSyntax,
            ClassName: className,
            Lineno:    m.GetLocation().GetMappedLineSpan().StartLinePosition.Line + 1,
            IsAsync:   m.Modifiers.Any(SyntaxKind.AsyncKeyword)
        );
    }

    private static bool IsTestMethod(MethodDeclarationSyntax m)
    {
        // Check for [Fact], [Theory], [Test] attributes
        foreach (var attrList in m.AttributeLists)
        {
            foreach (var attr in attrList.Attributes)
            {
                var name = attr.Name.ToString();
                if (name is "Fact" or "Theory" or "Test")
                    return true;
            }
        }
        // Fallback: naming convention
        var methodName = m.Identifier.ValueText;
        return methodName.StartsWith("Test_") || methodName.StartsWith("Should_");
    }

    private static bool IsFileIoCall(InvocationExpressionSyntax inv)
    {
        var name = inv.Expression.ToString();
        return name.Contains("File.Read") || name.Contains("File.Write") ||
               name.Contains("File.Exists") || name.Contains("File.Delete") ||
               name.Contains("File.Create") || name.Contains("File.Open") ||
               name.Contains("StreamReader") || name.Contains("StreamWriter") ||
               name.Contains("FileStream") ||
               name.Contains("Path.Combine") || name.Contains("Path.Exists") ||
               name.Contains("Path.GetTempPath");
    }

    private static string? InferLayer(string className) =>
        ClassToLayer.TryGetValue(className, out var layer) ? layer : null;

    private static string InferDirection(string methodName)
    {
        var lower = methodName.ToLowerInvariant();
        foreach (var (substring, direction) in NameToDirection)
        {
            if (lower.Contains(substring))
                return direction;
        }
        return "D10";
    }

    private static string[] ExtractTargetFunctions(MethodDeclarationSyntax method)
    {
        // Collect invocation expressions from both block body and expression body
        var bodyNodes = method.Body?.DescendantNodes()
            ?? method.ExpressionBody?.DescendantNodes()
            ?? Enumerable.Empty<SyntaxNode>();

        var targets = new HashSet<string>();
        foreach (var inv in bodyNodes.OfType<InvocationExpressionSyntax>())
        {
            string name = inv.Expression switch
            {
                MemberAccessExpressionSyntax memberAccess => memberAccess.Name.Identifier.ValueText,
                IdentifierNameSyntax identifier           => identifier.Identifier.ValueText,
                _ => ""
            };

            if (!string.IsNullOrEmpty(name) && !CsharpBuiltins.Contains(name))
                targets.Add(name);
        }

        return targets.OrderBy(t => t).ToArray();
    }

    private static string QualifyName(ClassDeclarationSyntax? cls, string methodName) =>
        cls != null ? $"{cls.Identifier.ValueText}.{methodName}" : methodName;
}