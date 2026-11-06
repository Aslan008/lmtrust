// main.rs — CLI entry point for lmtrust-rust tool.
//
// Usage:
//   lmtrust-rust <command> [file-path | --stdin] [options]
//
// Commands:
//   extract-functions    Extract all function/method declarations
//   count-tests          Count test methods (#[test] or test_*/should_*)
//   extract-markers      Extract #[lmtrust(layer=..., direction=...)] attributes
//   validate-syntax      Check if source is syntactically valid Rust
//   auto-detect-layers   Heuristically detect relevant test layers
//   all-functions        List all function/method names (qualified as Struct::method)
//   functions-at-lines   Find methods containing given line numbers (--lines "1,5,10")
//   parse-coverage       Parse a test file and extract coverage items

mod analyzers;
mod models;

use std::env;
use std::fs;
use std::io::{self, Read};

use analyzers::Analyzers;
use models::CountResultDto;

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        eprintln!(
            "Usage: lmtrust-rust <command> [file|--stdin] [options]\n\
             Commands: extract-functions, count-tests, extract-markers,\n\
                       validate-syntax, auto-detect-layers, all-functions,\n\
                       functions-at-lines, parse-coverage"
        );
        std::process::exit(1);
    }

    let command = &args[1];
    let source = match read_source(&args[1..]) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Error reading source: {}", e);
            std::process::exit(1);
        }
    };

    match execute_command(command, &source, &args) {
        Ok(json_str) => {
            println!("{}", json_str);
        }
        Err(e) => {
            eprintln!("Error: {}", e);
            std::process::exit(1);
        }
    }
}

fn execute_command(command: &str, source: &str, args: &[String]) -> Result<String, String> {
    match command {
        "extract-functions" => {
            let res = Analyzers::extract_functions(source);
            serde_json::to_string(&res).map_err(|e| e.to_string())
        }
        "count-tests" => {
            let count = Analyzers::count_tests(source);
            serde_json::to_string(&CountResultDto { count }).map_err(|e| e.to_string())
        }
        "extract-markers" => {
            let res = Analyzers::extract_markers(source);
            serde_json::to_string(&res).map_err(|e| e.to_string())
        }
        "validate-syntax" => {
            let res = Analyzers::validate_syntax(source);
            serde_json::to_string(&res).map_err(|e| e.to_string())
        }
        "auto-detect-layers" => {
            let res = Analyzers::auto_detect_layers(source);
            serde_json::to_string(&res).map_err(|e| e.to_string())
        }
        "all-functions" => {
            let res = Analyzers::all_function_names(source);
            serde_json::to_string(&res).map_err(|e| e.to_string())
        }
        "functions-at-lines" => {
            let lines = parse_line_args(args);
            let res = Analyzers::functions_containing_lines(source, &lines);
            serde_json::to_string(&res).map_err(|e| e.to_string())
        }
        "parse-coverage" => {
            let res = Analyzers::parse_coverage(source);
            serde_json::to_string(&res).map_err(|e| e.to_string())
        }
        _ => Err(format!("Unknown command: {}", command)),
    }
}

fn read_source(args: &[String]) -> io::Result<String> {
    // Check if there is a filename argument (not starting with --, and not the command itself)
    if args.len() > 1 && args[1] != "--stdin" && !args[1].starts_with("--") {
        return fs::read_to_string(&args[1]);
    }
    // Default: read from stdin
    let mut buffer = String::new();
    io::stdin().read_to_string(&mut buffer)?;
    Ok(buffer)
}

fn parse_line_args(args: &[String]) -> Vec<usize> {
    for arg in args {
        if let Some(stripped) = arg.strip_prefix("--lines=") {
            return stripped
                .split(',')
                .filter_map(|s| s.trim().parse().ok())
                .collect();
        }
    }

    if let Some(idx) = args.iter().position(|a| a == "--lines") {
        if idx + 1 < args.len() {
            return args[idx + 1]
                .split(',')
                .filter_map(|s| s.trim().parse().ok())
                .collect();
        }
    }

    Vec::new()
}
