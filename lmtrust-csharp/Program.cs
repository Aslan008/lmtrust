// Program.cs — CLI entry point for lmtrust-csharp tool.
//
// Usage:
//   lmtrust-csharp <command> [file-path | --stdin] [options]
//
// Commands:
//   extract-functions    Extract all method declarations
//   count-tests          Count test methods ([Fact]/[Theory]/[Test] or Test_*/Should_*)
//   extract-markers      Extract [Lmtrust(Layer=..., Direction=...)] attributes
//   validate-syntax      Check if source is syntactically valid C#
//   auto-detect-layers   Heuristically detect relevant test layers
//   all-functions        List all method names (qualified as Class.Method)
//   functions-at-lines   Find methods containing given line numbers (--lines "1,5,10")
//   parse-coverage       Parse a test file and extract coverage items
//
// Source is read from stdin when --stdin is passed or no file path is given.

using System.Text.Json;

namespace LmtrustCsharp;

class Program
{
    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        WriteIndented = false,
    };

    static async Task<int> Main(string[] args)
    {
        if (args.Length < 1)
        {
            await Console.Error.WriteLineAsync(
                "Usage: lmtrust-csharp <command> [file|--stdin] [options]\n" +
                "Commands: extract-functions, count-tests, extract-markers,\n" +
                "          validate-syntax, auto-detect-layers, all-functions,\n" +
                "          functions-at-lines, parse-coverage");
            return 1;
        }

        string command = args[0];
        string source = await ReadSourceAsync(args);

        try
        {
            object result = command switch
            {
                "extract-functions"   => Analyzers.ExtractFunctions(source),
                "count-tests"         => new CountResultDto(Analyzers.CountTests(source)),
                "extract-markers"     => Analyzers.ExtractMarkers(source),
                "validate-syntax"     => Analyzers.ValidateSyntax(source),
                "auto-detect-layers"  => Analyzers.AutoDetectLayers(source),
                "all-functions"       => Analyzers.AllFunctionNames(source),
                "functions-at-lines"  => Analyzers.FunctionsContainingLines(source, ParseLineArgs(args)),
                "parse-coverage"      => Analyzers.ParseCoverage(source),
                _ => throw new ArgumentException($"Unknown command: {command}")
            };

            Console.WriteLine(JsonSerializer.Serialize(result, result.GetType(), JsonOpts));
            return 0;
        }
        catch (Exception ex)
        {
            await Console.Error.WriteLineAsync($"Error: {ex.Message}");
            return 1;
        }
    }

    /// <summary>Read source code from a file path or stdin.</summary>
    static async Task<string> ReadSourceAsync(string[] args)
    {
        // args[1] could be a file path or "--stdin"
        if (args.Length > 1 && args[1] != "--stdin" && !args[1].StartsWith("--"))
        {
            return await File.ReadAllTextAsync(args[1]);
        }
        // Default: read from stdin
        return await Console.In.ReadToEndAsync();
    }

    /// <summary>Parse --lines "1,5,10" argument for functions-at-lines.</summary>
    static int[] ParseLineArgs(string[] args)
    {
        // Look for --lines=1,5,10
        var eqArg = args.FirstOrDefault(a => a.StartsWith("--lines="));
        if (eqArg != null)
        {
            return eqArg["--lines=".Length..]
                .Split(',', StringSplitOptions.RemoveEmptyEntries)
                .Select(int.Parse)
                .ToArray();
        }

        // Look for --lines 1,5,10
        int idx = Array.IndexOf(args, "--lines");
        if (idx >= 0 && idx + 1 < args.Length)
        {
            return args[idx + 1]
                .Split(',', StringSplitOptions.RemoveEmptyEntries)
                .Select(int.Parse)
                .ToArray();
        }

        return Array.Empty<int>();
    }
}