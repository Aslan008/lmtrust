// analyzers.rs — C++ source analysis for LMTrust.

use std::collections::HashSet;
use regex::Regex;

use crate::models::{
    CoverageItemDto, FunctionInfoDto, MarkerDto, ValidationResultDto,
};

pub struct Analyzers;

#[allow(dead_code)]
#[derive(Debug, Clone)]
struct ParsedFunction {
    name: String,
    class_name: String,
    params: Vec<String>,
    is_method: bool,
    lineno: usize,
    end_lineno: usize,
    is_async: bool,
    body: String,
}

#[allow(dead_code)]
#[derive(Debug, Clone)]
struct ParsedTest {
    suite_name: String,
    test_name: String,
    full_name: String,
    lineno: usize,
    end_lineno: usize,
    body: String,
    marker: Option<MarkerDto>,
}

impl Analyzers {
    fn class_to_layer(name: &str) -> Option<&'static str> {
        let clean = name.trim().to_lowercase().replace('_', "");
        match clean.as_str() {
            "testsmoke" | "smoke" => Some("L0"),
            "testcontract" | "contract" | "testcoordinates" | "coordinates" => Some("L1"),
            "testedgecases" | "edgecases" | "edgecase" => Some("L2"),
            "testproperties" | "properties" | "property" => Some("L3"),
            "testadversarial" | "adversarial" => Some("L4"),
            "testfallback" | "fallback" => Some("L4b"),
            "teststate" | "state" => Some("L5"),
            "testintegration" | "integration" | "testlayerconsistency" | "layerconsistency" => {
                Some("L6")
            }
            "testcompositional" | "compositional" | "composition" => Some("L7"),
            "testtemporal" | "temporal" | "time" => Some("L8"),
            "testnegativespace" | "negativespace" | "negative" => Some("L9"),
            _ => None,
        }
    }

    fn name_to_direction(name: &str) -> Option<&'static str> {
        let lower = name.to_lowercase();
        let map: &[(&[&str], &'static str)] = &[
            (
                &["nan", "inf", "overflow", "float", "numeric", "math", "divide", "zero"],
                "D1",
            ),
            (&["state", "transition", "dead", "alive", "lifecycle"], "D2"),
            (&["corrupt", "serial", "loss", "consistency", "data"], "D3"),
            (
                &["error", "throw", "catch", "panic", "fail", "raise", "exception", "fallback", "swallow"],
                "D4",
            ),
            (&["leak", "resource", "cleanup", "exhaust", "delete", "free", "destruct"], "D5"),
            (
                &[
                    "race", "concurrent", "thread", "async", "parallel", "mutex", "lock",
                    "atomic", "sync", "future",
                ],
                "D6",
            ),
            (&["compos", "chain", "sequence"], "D7"),
            (&["time", "temporal", "clock", "order", "delay", "timeout"], "D8"),
            (
                &["negative", "missing", "absence", "empty", "none", "null", "nullptr", "void"],
                "D9",
            ),
            (
                &["invariant", "monoton", "idempot", "bound", "conservation", "property"],
                "D10",
            ),
        ];

        for (keywords, dir) in map {
            for kw in *keywords {
                if lower.contains(kw) {
                    return Some(*dir);
                }
            }
        }
        None
    }

    fn cpp_builtins() -> HashSet<&'static str> {
        [
            "EXPECT_EQ", "EXPECT_NE", "EXPECT_TRUE", "EXPECT_FALSE", "EXPECT_LT", "EXPECT_LE",
            "EXPECT_GT", "EXPECT_GE", "EXPECT_NEAR", "EXPECT_THROW", "EXPECT_NO_THROW",
            "EXPECT_ANY_THROW", "EXPECT_STREQ", "EXPECT_STRNE", "EXPECT_DOUBLE_EQ", "EXPECT_FLOAT_EQ",
            "ASSERT_EQ", "ASSERT_NE", "ASSERT_TRUE", "ASSERT_FALSE", "ASSERT_LT", "ASSERT_LE",
            "ASSERT_GT", "ASSERT_GE", "ASSERT_NEAR", "ASSERT_THROW", "ASSERT_NO_THROW",
            "ASSERT_ANY_THROW", "ASSERT_STREQ", "ASSERT_STRNE", "ASSERT_DOUBLE_EQ", "ASSERT_FLOAT_EQ",
            "REQUIRE", "CHECK", "REQUIRE_FALSE", "CHECK_FALSE", "REQUIRE_THROWS", "CHECK_THROWS",
            "TEST", "TEST_F", "TEST_P", "TYPED_TEST", "TEST_CASE", "SECTION",
            "printf", "cout", "cin", "endl", "std", "string", "vector", "map", "unordered_map",
            "set", "unique_ptr", "shared_ptr", "make_unique", "make_shared", "move", "forward",
            "size", "empty", "push_back", "emplace_back", "auto", "return", "if", "else",
            "for", "while", "switch", "case", "new", "delete", "malloc", "free", "nullptr", "lmtrust",
        ]
        .into_iter()
        .collect()
    }

    // ── Internal parser ─────────────────────────────────────────────────────

    fn parse_all_functions(source: &str) -> Vec<ParsedFunction> {
        let mut functions = Vec::new();

        // Regex for C++ functions/methods (regular functions with return type or constructors with optional init list)
        let fn_regex = Regex::new(
            r#"(?m)(?:(?:virtual|static|inline|explicit|constexpr|async|extern)\s+)*(?:(?:[\w:<>&*~]+\s+)?(?:([\w]+)::)?([\w~]+))\s*\(([^)]*)\)\s*(?:const|override|final|noexcept)*\s*(?::\s*[^{]+)?\{"#
        ).unwrap();

        let class_regex = Regex::new(r#"(?m)(?:class|struct)\s+([\w]+)(?:\s*:\s*(?:public|protected|private)\s+[\w]+)?\s*\{"#).unwrap();

        // Track class scopes by bracket positions
        let mut class_spans: Vec<(String, usize, usize)> = Vec::new();
        for cap in class_regex.captures_iter(source) {
            let class_name = cap[1].to_string();
            let start_pos = cap.get(0).unwrap().start();
            let lineno = source[..start_pos].matches('\n').count() + 1;
            let end_pos = Self::find_matching_brace(source, cap.get(0).unwrap().end() - 1);
            let end_lineno = source[..end_pos].matches('\n').count() + 1;
            class_spans.push((class_name, lineno, end_lineno));
        }

        // Exclude control flow keywords from function matches
        let control_keywords: HashSet<&str> = [
            "if", "for", "while", "switch", "catch", "TEST", "TEST_F", "TEST_P",
            "TYPED_TEST", "TEST_CASE", "SECTION", "return", "throw",
        ].into_iter().collect();

        let mut func_byte_spans: Vec<(usize, usize)> = Vec::new();

        for cap in fn_regex.captures_iter(source) {
            let qual_class = cap.get(1).map(|m| m.as_str().to_string());
            let name = cap[2].to_string();

            if control_keywords.contains(name.as_str()) {
                continue;
            }

            let start_pos = cap.get(0).unwrap().start();

            // Skip if this match starts inside the body of an already parsed function (e.g. lambda / local call)
            if func_byte_spans.iter().any(|(s, e)| *s < start_pos && start_pos < *e) {
                continue;
            }

            // Check prefix before match: if preceded by return, =, (, etc., it is an expression, not a function
            let prefix = source[..start_pos].trim_end();
            if prefix.ends_with("return") || prefix.ends_with('=') || prefix.ends_with('(') || prefix.ends_with(',') {
                continue;
            }

            let params_raw = &cap[3];
            let params = Self::parse_params(params_raw);

            let lineno = source[..start_pos].matches('\n').count() + 1;
            let open_brace_pos = cap.get(0).unwrap().end() - 1;
            let close_brace_pos = Self::find_matching_brace(source, open_brace_pos);
            let end_lineno = source[..close_brace_pos].matches('\n').count() + 1;

            func_byte_spans.push((start_pos, close_brace_pos));

            let body = if close_brace_pos > open_brace_pos {
                source[open_brace_pos + 1..close_brace_pos].to_string()
            } else {
                String::new()
            };

            // Determine enclosing class
            let mut class_name = qual_class.unwrap_or_default();
            let mut is_method = !class_name.is_empty();

            if class_name.is_empty() {
                for (c_name, start_l, end_l) in &class_spans {
                    if *start_l <= lineno && lineno <= *end_l {
                        class_name = c_name.clone();
                        is_method = true;
                        break;
                    }
                }
            }

            // Check async
            let full_sig = &source[start_pos..open_brace_pos];
            let is_async = full_sig.contains("future") || full_sig.contains("async") || body.contains("co_await") || body.contains("std::async");

            functions.push(ParsedFunction {
                name,
                class_name,
                params,
                is_method,
                lineno,
                end_lineno,
                is_async,
                body,
            });
        }

        functions
    }

    fn parse_all_tests(source: &str) -> Vec<ParsedTest> {
        let mut tests = Vec::new();

        // 1. GoogleTest macros: TEST(Suite, Name), TEST_F(Suite, Name), TEST_P(Suite, Name)
        let gtest_regex = Regex::new(
            r#"(?m)(?:TEST|TEST_F|TEST_P|TYPED_TEST)\s*\(\s*([\w]+)\s*,\s*([\w]+)\s*\)\s*\{"#
        ).unwrap();

        for cap in gtest_regex.captures_iter(source) {
            let suite_name = cap[1].to_string();
            let test_name = cap[2].to_string();
            let full_name = format!("{}.{}", suite_name, test_name);

            let start_pos = cap.get(0).unwrap().start();
            let lineno = source[..start_pos].matches('\n').count() + 1;
            let open_brace_pos = cap.get(0).unwrap().end() - 1;
            let close_brace_pos = Self::find_matching_brace(source, open_brace_pos);
            let end_lineno = source[..close_brace_pos].matches('\n').count() + 1;

            let body = if close_brace_pos > open_brace_pos {
                source[open_brace_pos + 1..close_brace_pos].to_string()
            } else {
                String::new()
            };

            // Look for marker before or inside test
            let prev_boundary = source[..start_pos].rfind('}').map(|p| p + 1).unwrap_or(0);
            let pre_snippet = &source[prev_boundary..start_pos];
            let marker = Self::parse_lmtrust_marker(pre_snippet).or_else(|| Self::parse_lmtrust_marker(&body));

            tests.push(ParsedTest {
                suite_name,
                test_name,
                full_name,
                lineno,
                end_lineno,
                body,
                marker,
            });
        }

        // 2. Catch2: TEST_CASE("name", "[tag]")
        let catch2_regex = Regex::new(
            r#"(?m)TEST_CASE\s*\(\s*"([^"]+)"(?:\s*,\s*"([^"]*)")?\s*\)\s*\{"#
        ).unwrap();

        for cap in catch2_regex.captures_iter(source) {
            let test_name = cap[1].to_string();
            let tags = cap.get(2).map(|m| m.as_str().to_string()).unwrap_or_default();

            let start_pos = cap.get(0).unwrap().start();
            let lineno = source[..start_pos].matches('\n').count() + 1;
            let open_brace_pos = cap.get(0).unwrap().end() - 1;
            let close_brace_pos = Self::find_matching_brace(source, open_brace_pos);
            let end_lineno = source[..close_brace_pos].matches('\n').count() + 1;

            let body = if close_brace_pos > open_brace_pos {
                source[open_brace_pos + 1..close_brace_pos].to_string()
            } else {
                String::new()
            };

            let prev_boundary = source[..start_pos].rfind('}').map(|p| p + 1).unwrap_or(0);
            let pre_snippet = &source[prev_boundary..start_pos];
            let marker = Self::parse_lmtrust_marker(&tags)
                .or_else(|| Self::parse_lmtrust_marker(pre_snippet))
                .or_else(|| Self::parse_lmtrust_marker(&body));

            tests.push(ParsedTest {
                suite_name: "Catch2".to_string(),
                test_name: test_name.clone(),
                full_name: test_name,
                lineno,
                end_lineno,
                body,
                marker,
            });
        }

        tests
    }

    fn parse_lmtrust_marker(text: &str) -> Option<MarkerDto> {
        let lower = text.to_lowercase();
        if !lower.contains("lmtrust") {
            return None;
        }

        let mut layer: Option<String> = None;
        let mut direction: Option<String> = None;

        for l in [
            "l0", "l1", "l2", "l3", "l4b", "l4", "l5", "l6", "l7", "l8", "l9",
        ] {
            if lower.contains(&format!("layer = \"{}\"", l))
                || lower.contains(&format!("\"{}\"", l))
                || lower.contains(&format!("layer=\"{}\"", l))
                || lower.contains(&format!("[{}]", l))
            {
                layer = Some(l.to_uppercase());
                break;
            }
        }

        for d in [
            "d10", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "d8", "d9",
        ] {
            if lower.contains(&format!("direction = \"{}\"", d))
                || lower.contains(&format!("\"{}\"", d))
                || lower.contains(&format!("direction=\"{}\"", d))
                || lower.contains(&format!("[{}]", d))
            {
                direction = Some(d.to_uppercase());
                break;
            }
        }

        if let (Some(l), Some(d)) = (layer, direction) {
            Some(MarkerDto {
                layer: l,
                direction: d,
            })
        } else {
            None
        }
    }

    fn find_matching_brace(source: &str, open_pos: usize) -> usize {
        let bytes = source.as_bytes();
        let mut depth = 0;
        let mut in_string = false;
        let mut in_char = false;

        for i in open_pos..bytes.len() {
            let b = bytes[i];
            if in_string {
                if b == b'"' && (i == 0 || bytes[i - 1] != b'\\') {
                    in_string = false;
                }
            } else if in_char {
                if b == b'\'' && (i == 0 || bytes[i - 1] != b'\\') {
                    in_char = false;
                }
            } else {
                match b {
                    b'"' => in_string = true,
                    b'\'' => in_char = true,
                    b'{' => depth += 1,
                    b'}' => {
                        depth -= 1;
                        if depth == 0 {
                            return i;
                        }
                    }
                    _ => {}
                }
            }
        }
        source.len()
    }

    fn parse_params(raw: &str) -> Vec<String> {
        if raw.trim().is_empty() {
            return Vec::new();
        }
        let mut params = Vec::new();
        for param in raw.split(',') {
            let p = param.trim();
            if p.is_empty() || p == "void" {
                continue;
            }
            // Param is usually "Type name" or "Type &name" or "Type* name"
            let parts: Vec<&str> = p.split_whitespace().collect();
            if let Some(last) = parts.last() {
                let name = last.trim_matches(|c: char| !c.is_alphanumeric() && c != '_');
                if !name.is_empty() {
                    params.push(name.to_string());
                }
            }
        }
        params
    }

    fn extract_target_calls(body: &str) -> Vec<String> {
        let builtins = Self::cpp_builtins();
        let mut targets = Vec::new();

        let call_regex = Regex::new(r#"(?:([\w]+)::)?([\w]+)\s*\("#).unwrap();
        for cap in call_regex.captures_iter(body) {
            let func_name = cap[2].to_string();
            if !builtins.contains(func_name.as_str()) && !targets.contains(&func_name) {
                targets.push(func_name);
            }
        }

        targets
    }

    // ── Public APIs ─────────────────────────────────────────────────────────

    pub fn extract_functions(source: &str) -> Vec<FunctionInfoDto> {
        let funcs = Self::parse_all_functions(source);
        funcs
            .into_iter()
            .map(|f| FunctionInfoDto {
                name: f.name,
                params: f.params,
                is_method: f.is_method,
                class_name: f.class_name,
                lineno: f.lineno,
                is_async: f.is_async,
            })
            .collect()
    }

    pub fn count_tests(source: &str) -> usize {
        let tests = Self::parse_all_tests(source);
        if !tests.is_empty() {
            return tests.len();
        }

        // Fallback: search for void test_*() functions
        let funcs = Self::parse_all_functions(source);
        funcs
            .into_iter()
            .filter(|f| f.name.starts_with("test_") || f.name.starts_with("Test_") || f.name.starts_with("should_"))
            .count()
    }

    pub fn extract_markers(source: &str) -> Vec<MarkerDto> {
        let tests = Self::parse_all_tests(source);
        let mut markers = Vec::new();

        for t in tests {
            if let Some(m) = t.marker {
                markers.push(m);
            }
        }

        // Also check standalone markers in comments / attributes
        let marker_regex = Regex::new(r#"(?i)lmtrust[^\n\r]*"#).unwrap();
        for mat in marker_regex.find_iter(source) {
            if let Some(m) = Self::parse_lmtrust_marker(mat.as_str()) {
                if !markers.iter().any(|existing| existing.layer == m.layer && existing.direction == m.direction) {
                    markers.push(m);
                }
            }
        }

        markers
    }

    pub fn validate_syntax(source: &str) -> ValidationResultDto {
        let trimmed = source.trim();
        if trimmed.is_empty() {
            return ValidationResultDto {
                valid: false,
                errors: vec!["Empty source".to_string()],
            };
        }

        // Check brace balance
        let mut brace_depth = 0;
        let mut in_string = false;
        let mut in_char = false;
        let bytes = source.as_bytes();

        for i in 0..bytes.len() {
            let b = bytes[i];
            if in_string {
                if b == b'"' && (i == 0 || bytes[i - 1] != b'\\') {
                    in_string = false;
                }
            } else if in_char {
                if b == b'\'' && (i == 0 || bytes[i - 1] != b'\\') {
                    in_char = false;
                }
            } else {
                match b {
                    b'"' => in_string = true,
                    b'\'' => in_char = true,
                    b'{' => brace_depth += 1,
                    b'}' => {
                        brace_depth -= 1;
                        if brace_depth < 0 {
                            return ValidationResultDto {
                                valid: false,
                                errors: vec!["Unmatched closing brace '}'".to_string()],
                            };
                        }
                    }
                    _ => {}
                }
            }
        }

        if brace_depth != 0 {
            return ValidationResultDto {
                valid: false,
                errors: vec!["Unbalanced braces '{ ... }'".to_string()],
            };
        }

        // Must contain at least one class, struct, function, namespace, include, or test
        let has_declarations = source.contains("#include")
            || source.contains("class ")
            || source.contains("struct ")
            || source.contains("namespace ")
            || source.contains("TEST(")
            || source.contains("TEST_F(")
            || source.contains("void ")
            || source.contains("int ")
            || source.contains("double ")
            || source.contains("auto ");

        if !has_declarations {
            return ValidationResultDto {
                valid: false,
                errors: vec!["No C++ class, struct, function, or declaration found".to_string()],
            };
        }

        ValidationResultDto {
            valid: true,
            errors: Vec::new(),
        }
    }

    pub fn auto_detect_layers(source: &str) -> Vec<String> {
        let mut layers = vec!["L0".to_string(), "L1".to_string()];

        let has_state = source.contains("class ") || source.contains("struct ") || source.contains("private:") || source.contains("protected:");
        if has_state {
            layers.push("L5".to_string());
            layers.push("L4b".to_string());
        }

        let has_file_io = source.contains("fstream")
            || source.contains("ifstream")
            || source.contains("ofstream")
            || source.contains("fopen")
            || source.contains("fread")
            || source.contains("filesystem");
        if has_file_io {
            layers.push("L6".to_string());
            layers.push("L4b".to_string());
        }

        let funcs = Self::parse_all_functions(source);
        if !funcs.is_empty() {
            layers.push("L2".to_string());
            layers.push("L3".to_string());
            layers.push("L4".to_string());
        }

        let has_concurrency = source.contains("<thread>")
            || source.contains("std::thread")
            || source.contains("std::mutex")
            || source.contains("std::atomic")
            || source.contains("std::async")
            || source.contains("std::future");
        if has_concurrency {
            layers.push("D6".to_string());
        }

        let mut seen = HashSet::new();
        layers.into_iter().filter(|l| seen.insert(l.clone())).collect()
    }

    pub fn all_function_names(source: &str) -> Vec<String> {
        let funcs = Self::parse_all_functions(source);
        funcs
            .into_iter()
            .map(|f| {
                if !f.class_name.is_empty() {
                    format!("{}::{}", f.class_name, f.name)
                } else {
                    f.name
                }
            })
            .collect()
    }

    pub fn functions_containing_lines(source: &str, line_numbers: &[usize]) -> Vec<String> {
        let funcs = Self::parse_all_functions(source);
        let line_set: HashSet<usize> = line_numbers.iter().copied().collect();
        let mut found = HashSet::new();

        for f in funcs {
            if line_set.iter().any(|&ln| f.lineno <= ln && ln <= f.end_lineno) {
                let name = if !f.class_name.is_empty() {
                    format!("{}::{}", f.class_name, f.name)
                } else {
                    f.name
                };
                found.insert(name);
            }
        }

        let mut result: Vec<String> = found.into_iter().collect();
        result.sort();
        result
    }

    pub fn parse_coverage(source: &str) -> Vec<CoverageItemDto> {
        let tests = Self::parse_all_tests(source);
        let mut items = Vec::new();

        for t in tests {
            let (layer, direction, source_type) = if let Some(m) = t.marker {
                (m.layer, m.direction, "marker".to_string())
            } else {
                let inf_layer = Self::class_to_layer(&t.suite_name)
                    .or_else(|| {
                        if t.test_name.starts_with("TestSmoke") || t.test_name.starts_with("test_smoke") {
                            Some("L0")
                        } else if t.test_name.starts_with("TestContract") || t.test_name.starts_with("test_contract") {
                            Some("L1")
                        } else if t.test_name.starts_with("TestEdge") || t.test_name.starts_with("test_edge") {
                            Some("L2")
                        } else if t.test_name.starts_with("TestProp") || t.test_name.starts_with("test_prop") {
                            Some("L3")
                        } else if t.test_name.starts_with("TestAdversarial") || t.test_name.starts_with("test_adversarial") {
                            Some("L4")
                        } else if t.test_name.starts_with("TestFallback") || t.test_name.starts_with("test_fallback") {
                            Some("L4b")
                        } else if t.test_name.starts_with("TestState") || t.test_name.starts_with("test_state") {
                            Some("L5")
                        } else if t.test_name.starts_with("TestIntegration") || t.test_name.starts_with("test_integration") {
                            Some("L6")
                        } else {
                            None
                        }
                    });

                let inf_dir = Self::name_to_direction(&t.test_name).unwrap_or("D10");

                match inf_layer {
                    Some(l) => (l.to_string(), inf_dir.to_string(), "inferred".to_string()),
                    None => continue,
                }
            };

            let target_functions = Self::extract_target_calls(&t.body);

            items.push(CoverageItemDto {
                name: t.full_name,
                class_name: t.suite_name,
                layer,
                direction,
                source: source_type,
                lineno: t.lineno,
                target_functions,
            });
        }

        items
    }
}
