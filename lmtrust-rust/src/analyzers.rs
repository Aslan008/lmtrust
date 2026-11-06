// analyzers.rs — syn-based Rust source analysis for LMTrust.

use std::collections::HashSet;
use syn::spanned::Spanned;
use syn::visit::Visit;
use syn::{
    Attribute, Expr, ExprCall, ExprMethodCall, FnArg, ImplItem, Item, ItemFn, ItemImpl,
    ItemStruct, Pat, PatType, TraitItem, Type,
};

use crate::models::{
    CoverageItemDto, FunctionInfoDto, MarkerDto, ValidationResultDto,
};

pub struct Analyzers;

impl Analyzers {
    // ── Class/Mod to Layer mapping ──────────────────────────────────────────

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

    // ── Name to Direction mapping ───────────────────────────────────────────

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
                &["error", "panic", "err", "fail", "raise", "exception", "fallback", "swallow"],
                "D4",
            ),
            (&["leak", "resource", "cleanup", "exhaust"], "D5"),
            (
                &[
                    "race", "concurrent", "thread", "async", "parallel", "tokio", "mutex", "lock",
                    "sync",
                ],
                "D6",
            ),
            (&["compos", "chain", "sequence"], "D7"),
            (&["time", "temporal", "clock", "order", "delay", "timeout"], "D8"),
            (
                &["negative", "missing", "absence", "empty", "none", "null", "void"],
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

    fn rust_builtins() -> HashSet<&'static str> {
        [
            "assert", "assert_eq", "assert_ne", "panic", "todo", "unimplemented", "unreachable",
            "println", "print", "eprintln", "eprint", "format", "vec", "Ok", "Err", "Some",
            "None", "unwrap", "expect", "clone", "to_string", "to_owned", "into", "from",
            "as_ref", "as_mut", "default", "new", "Box", "Rc", "Arc", "RefCell", "Mutex",
            "RwLock", "String", "Vec", "Option", "Result", "drop", "len", "is_empty",
            "iter", "into_iter", "collect", "map", "filter", "push", "pop", "insert",
        ]
        .into_iter()
        .collect()
    }

    // ── Public APIs ─────────────────────────────────────────────────────────

    /// Extract all function and method signatures from Rust source.
    pub fn extract_functions(source: &str) -> Vec<FunctionInfoDto> {
        let Ok(file) = syn::parse_file(source) else {
            return Vec::new();
        };

        let mut functions = Vec::new();
        Self::collect_functions_from_items(&file.items, "", &mut functions);
        functions
    }

    fn collect_functions_from_items(
        items: &[Item],
        parent_class: &str,
        acc: &mut Vec<FunctionInfoDto>,
    ) {
        for item in items {
            match item {
                Item::Fn(f) => {
                    let name = f.sig.ident.to_string();
                    let params = Self::extract_fn_params(&f.sig.inputs);
                    let lineno = f.sig.ident.span().start().line;
                    let is_async = f.sig.asyncness.is_some();

                    acc.push(FunctionInfoDto {
                        name,
                        params,
                        is_method: !parent_class.is_empty(),
                        class_name: parent_class.to_string(),
                        lineno,
                        is_async,
                    });
                }
                Item::Impl(imp) => {
                    let type_name = Self::type_to_string(&imp.self_ty);
                    for impl_item in &imp.items {
                        if let ImplItem::Fn(m) = impl_item {
                            let name = m.sig.ident.to_string();
                            let params = Self::extract_fn_params(&m.sig.inputs);
                            let lineno = m.sig.ident.span().start().line;
                            let is_async = m.sig.asyncness.is_some();

                            acc.push(FunctionInfoDto {
                                name,
                                params,
                                is_method: true,
                                class_name: type_name.clone(),
                                lineno,
                                is_async,
                            });
                        }
                    }
                }
                Item::Trait(tr) => {
                    let trait_name = tr.ident.to_string();
                    for trait_item in &tr.items {
                        if let TraitItem::Fn(m) = trait_item {
                            let name = m.sig.ident.to_string();
                            let params = Self::extract_fn_params(&m.sig.inputs);
                            let lineno = m.sig.ident.span().start().line;
                            let is_async = m.sig.asyncness.is_some();

                            acc.push(FunctionInfoDto {
                                name,
                                params,
                                is_method: true,
                                class_name: trait_name.clone(),
                                lineno,
                                is_async,
                            });
                        }
                    }
                }
                Item::Mod(m) => {
                    if let Some((_, ref mod_items)) = m.content {
                        // Recurse into modules
                        Self::collect_functions_from_items(mod_items, parent_class, acc);
                    }
                }
                _ => {}
            }
        }
    }

    /// Count test functions (#[test], #[tokio::test], test_*, should_*).
    pub fn count_tests(source: &str) -> usize {
        let Ok(file) = syn::parse_file(source) else {
            return 0;
        };

        let mut count = 0;
        Self::count_tests_in_items(&file.items, &mut count);
        count
    }

    fn count_tests_in_items(items: &[Item], count: &mut usize) {
        for item in items {
            match item {
                Item::Fn(f) => {
                    if Self::is_test_fn(&f.attrs, &f.sig.ident.to_string()) {
                        *count += 1;
                    }
                }
                Item::Impl(imp) => {
                    for impl_item in &imp.items {
                        if let ImplItem::Fn(m) = impl_item {
                            if Self::is_test_fn(&m.attrs, &m.sig.ident.to_string()) {
                                *count += 1;
                            }
                        }
                    }
                }
                Item::Mod(m) => {
                    if let Some((_, ref mod_items)) = m.content {
                        Self::count_tests_in_items(mod_items, count);
                    }
                }
                _ => {}
            }
        }
    }

    /// Extract all #[lmtrust(layer = "...", direction = "...")] markers.
    pub fn extract_markers(source: &str) -> Vec<MarkerDto> {
        let Ok(file) = syn::parse_file(source) else {
            return Vec::new();
        };

        let mut markers = Vec::new();
        Self::extract_markers_from_items(&file.items, &mut markers);
        markers
    }

    fn extract_markers_from_items(items: &[Item], markers: &mut Vec<MarkerDto>) {
        for item in items {
            match item {
                Item::Fn(f) => {
                    if let Some(m) = Self::parse_lmtrust_attr(&f.attrs) {
                        markers.push(m);
                    }
                }
                Item::Impl(imp) => {
                    if let Some(m) = Self::parse_lmtrust_attr(&imp.attrs) {
                        markers.push(m);
                    }
                    for impl_item in &imp.items {
                        if let ImplItem::Fn(f) = impl_item {
                            if let Some(m) = Self::parse_lmtrust_attr(&f.attrs) {
                                markers.push(m);
                            }
                        }
                    }
                }
                Item::Mod(m) => {
                    if let Some(marker) = Self::parse_lmtrust_attr(&m.attrs) {
                        markers.push(marker);
                    }
                    if let Some((_, ref mod_items)) = m.content {
                        Self::extract_markers_from_items(mod_items, markers);
                    }
                }
                Item::Struct(s) => {
                    if let Some(m) = Self::parse_lmtrust_attr(&s.attrs) {
                        markers.push(m);
                    }
                }
                _ => {}
            }
        }
    }

    /// Validate syntax of Rust source code.
    pub fn validate_syntax(source: &str) -> ValidationResultDto {
        if source.trim().is_empty() {
            return ValidationResultDto {
                valid: false,
                errors: vec!["Empty source".to_string()],
            };
        }

        match syn::parse_file(source) {
            Ok(file) => {
                let has_declarations = file.items.iter().any(|item| {
                    matches!(
                        item,
                        Item::Fn(_)
                            | Item::Struct(_)
                            | Item::Enum(_)
                            | Item::Trait(_)
                            | Item::Impl(_)
                            | Item::Mod(_)
                            | Item::Const(_)
                            | Item::Static(_)
                            | Item::Type(_)
                            | Item::Use(_)
                            | Item::Macro(_)
                    )
                });

                if !has_declarations {
                    ValidationResultDto {
                        valid: false,
                        errors: vec!["No struct, enum, fn, or mod declaration found".to_string()],
                    }
                } else {
                    ValidationResultDto {
                        valid: true,
                        errors: Vec::new(),
                    }
                }
            }
            Err(e) => ValidationResultDto {
                valid: false,
                errors: vec![e.to_string()],
            },
        }
    }

    /// Heuristically detect which test layers are relevant for Rust source.
    pub fn auto_detect_layers(source: &str) -> Vec<String> {
        let Ok(file) = syn::parse_file(source) else {
            return vec!["L0".to_string(), "L1".to_string()];
        };

        let mut layers = vec!["L0".to_string(), "L1".to_string()];

        let has_state = false;
        let has_file_io = false;
        let has_methods = false;
        let has_concurrency = false;

        struct Visitor {
            has_state: bool,
            has_file_io: bool,
            has_methods: bool,
            has_concurrency: bool,
        }

        impl<'ast> Visit<'ast> for Visitor {
            fn visit_item_struct(&mut self, i: &'ast ItemStruct) {
                if !i.fields.is_empty() {
                    self.has_state = true;
                }
                syn::visit::visit_item_struct(self, i);
            }

            fn visit_item_impl(&mut self, i: &'ast ItemImpl) {
                for item in &i.items {
                    if let ImplItem::Fn(f) = item {
                        self.has_methods = true;
                        for input in &f.sig.inputs {
                            if let FnArg::Receiver(r) = input {
                                if r.mutability.is_some() {
                                    self.has_state = true;
                                }
                            }
                        }
                    }
                }
                syn::visit::visit_item_impl(self, i);
            }

            fn visit_item_fn(&mut self, i: &'ast ItemFn) {
                self.has_methods = true;
                if i.sig.asyncness.is_some() {
                    self.has_concurrency = true;
                }
                syn::visit::visit_item_fn(self, i);
            }

            fn visit_expr_call(&mut self, i: &'ast ExprCall) {
                let func_str = quote::quote!(#i).to_string();
                if func_str.contains("File")
                    || func_str.contains("fs")
                    || func_str.contains("read_to_string")
                    || func_str.contains("write")
                    || func_str.contains("OpenOptions")
                {
                    self.has_file_io = true;
                }
                if func_str.contains("spawn")
                    || func_str.contains("thread")
                    || func_str.contains("Mutex")
                    || func_str.contains("RwLock")
                    || func_str.contains("channel")
                    || func_str.contains("mpsc")
                {
                    self.has_concurrency = true;
                }
                syn::visit::visit_expr_call(self, i);
            }

            fn visit_expr_method_call(&mut self, i: &'ast ExprMethodCall) {
                let method = i.method.to_string();
                if method == "read" || method == "read_to_string" || method == "write_all" {
                    self.has_file_io = true;
                }
                if method == "lock" || method == "spawn" || method == "send" || method == "recv" {
                    self.has_concurrency = true;
                }
                syn::visit::visit_expr_method_call(self, i);
            }
        }

        let mut visitor = Visitor {
            has_state,
            has_file_io,
            has_methods,
            has_concurrency,
        };
        visitor.visit_file(&file);

        if visitor.has_state {
            layers.push("L5".to_string());
            layers.push("L4b".to_string());
        }
        if visitor.has_file_io {
            layers.push("L6".to_string());
            layers.push("L4b".to_string());
        }
        if visitor.has_methods {
            layers.push("L2".to_string());
            layers.push("L3".to_string());
            layers.push("L4".to_string());
        }
        if visitor.has_concurrency {
            layers.push("D6".to_string());
        }

        let mut seen = HashSet::new();
        layers.into_iter().filter(|l| seen.insert(l.clone())).collect()
    }

    /// List all function and method names qualified as Struct::method or fn_name.
    pub fn all_function_names(source: &str) -> Vec<String> {
        let funcs = Self::extract_functions(source);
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

    /// Find functions containing any of the given line numbers.
    pub fn functions_containing_lines(source: &str, line_numbers: &[usize]) -> Vec<String> {
        let Ok(file) = syn::parse_file(source) else {
            return Vec::new();
        };

        let line_set: HashSet<usize> = line_numbers.iter().copied().collect();
        let mut found = HashSet::new();

        Self::find_functions_at_lines_in_items(&file.items, "", &line_set, &mut found);

        let mut result: Vec<String> = found.into_iter().collect();
        result.sort();
        result
    }

    fn find_functions_at_lines_in_items(
        items: &[Item],
        parent_class: &str,
        line_set: &HashSet<usize>,
        found: &mut HashSet<String>,
    ) {
        for item in items {
            match item {
                Item::Fn(f) => {
                    let start = f.sig.ident.span().start().line;
                    let end = f.block.span().end().line;
                    if line_set.iter().any(|&ln| start <= ln && ln <= end) {
                        let name = if !parent_class.is_empty() {
                            format!("{}::{}", parent_class, f.sig.ident)
                        } else {
                            f.sig.ident.to_string()
                        };
                        found.insert(name);
                    }
                }
                Item::Impl(imp) => {
                    let type_name = Self::type_to_string(&imp.self_ty);
                    for impl_item in &imp.items {
                        if let ImplItem::Fn(f) = impl_item {
                            let start = f.sig.ident.span().start().line;
                            let end = f.block.span().end().line;
                            if line_set.iter().any(|&ln| start <= ln && ln <= end) {
                                found.insert(format!("{}::{}", type_name, f.sig.ident));
                            }
                        }
                    }
                }
                Item::Mod(m) => {
                    if let Some((_, ref mod_items)) = m.content {
                        Self::find_functions_at_lines_in_items(
                            mod_items,
                            parent_class,
                            line_set,
                            found,
                        );
                    }
                }
                _ => {}
            }
        }
    }

    /// Parse a Rust test file and extract coverage items.
    pub fn parse_coverage(source: &str) -> Vec<CoverageItemDto> {
        let Ok(file) = syn::parse_file(source) else {
            return Vec::new();
        };

        let mut items = Vec::new();
        Self::parse_coverage_in_items(&file.items, "", None, &mut items);
        items
    }

    fn parse_coverage_in_items(
        items: &[Item],
        mod_name: &str,
        parent_marker: Option<&MarkerDto>,
        acc: &mut Vec<CoverageItemDto>,
    ) {
        for item in items {
            match item {
                Item::Fn(f) => {
                    let fn_name = f.sig.ident.to_string();
                    let is_test = Self::is_test_fn(&f.attrs, &fn_name);
                    if !is_test {
                        continue;
                    }

                    let lineno = f.sig.ident.span().start().line;

                    // 1. Check for explicit marker on function
                    let marker = Self::parse_lmtrust_attr(&f.attrs)
                        .or_else(|| parent_marker.cloned());

                    let (layer, direction, source_type) = if let Some(m) = marker {
                        (m.layer, m.direction, "marker".to_string())
                    } else {
                        // Inferred: module name -> layer, function name -> direction
                        let inf_layer = Self::class_to_layer(mod_name)
                            .or_else(|| {
                                // Try inferring from function name prefix: test_smoke_* -> L0
                                if fn_name.starts_with("test_smoke") {
                                    Some("L0")
                                } else if fn_name.starts_with("test_contract") {
                                    Some("L1")
                                } else if fn_name.starts_with("test_edge") {
                                    Some("L2")
                                } else if fn_name.starts_with("test_prop") {
                                    Some("L3")
                                } else if fn_name.starts_with("test_adversarial") {
                                    Some("L4")
                                } else if fn_name.starts_with("test_fallback") {
                                    Some("L4b")
                                } else if fn_name.starts_with("test_state") {
                                    Some("L5")
                                } else if fn_name.starts_with("test_integration") {
                                    Some("L6")
                                } else if fn_name.starts_with("test_compositional") {
                                    Some("L7")
                                } else if fn_name.starts_with("test_temporal") {
                                    Some("L8")
                                } else if fn_name.starts_with("test_negative") {
                                    Some("L9")
                                } else {
                                    None
                                }
                            });

                        let inf_dir = Self::name_to_direction(&fn_name).unwrap_or("D10");

                        match inf_layer {
                            Some(l) => (l.to_string(), inf_dir.to_string(), "inferred".to_string()),
                            None => continue, // Cannot classify without a layer
                        }
                    };

                    let target_functions = Self::extract_target_functions_from_block(&f.block);

                    acc.push(CoverageItemDto {
                        name: fn_name,
                        class_name: mod_name.to_string(),
                        layer,
                        direction,
                        source: source_type,
                        lineno,
                        target_functions,
                    });
                }
                Item::Mod(m) => {
                    let inner_mod_name = m.ident.to_string();
                    let mod_marker = Self::parse_lmtrust_attr(&m.attrs);
                    let effective_marker = mod_marker.as_ref().or(parent_marker);

                    if let Some((_, ref mod_items)) = m.content {
                        Self::parse_coverage_in_items(
                            mod_items,
                            &inner_mod_name,
                            effective_marker,
                            acc,
                        );
                    }
                }
                _ => {}
            }
        }
    }

    // ── Helper functions ────────────────────────────────────────────────────

    fn is_test_fn(attrs: &[Attribute], name: &str) -> bool {
        for attr in attrs {
            let path_str = quote::quote!(#attr).to_string();
            if path_str.contains("test") {
                return true;
            }
        }
        name.starts_with("test_") || name.starts_with("should_")
    }

    fn parse_lmtrust_attr(attrs: &[Attribute]) -> Option<MarkerDto> {
        for attr in attrs {
            let attr_str = quote::quote!(#attr).to_string();
            // Matches #[lmtrust(...)] or doc comments with @lmtrust
            if !attr_str.contains("lmtrust") {
                continue;
            }

            let mut layer: Option<String> = None;
            let mut direction: Option<String> = None;

            // Extract layer and direction via simple regex / token matching
            let lower = attr_str.to_lowercase();
            // Look for layer = "..." or "L0"
            for l in [
                "l0", "l1", "l2", "l3", "l4b", "l4", "l5", "l6", "l7", "l8", "l9",
            ] {
                if lower.contains(&format!("layer = \"{}\"", l))
                    || lower.contains(&format!("\"{}\"", l))
                    || lower.contains(&format!("layer=\"{}\"", l))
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
                {
                    direction = Some(d.to_uppercase());
                    break;
                }
            }

            if let (Some(l), Some(d)) = (layer, direction) {
                return Some(MarkerDto {
                    layer: l,
                    direction: d,
                });
            }
        }
        None
    }

    fn extract_fn_params(inputs: &syn::punctuated::Punctuated<FnArg, syn::token::Comma>) -> Vec<String> {
        let mut params = Vec::new();
        for arg in inputs {
            match arg {
                FnArg::Receiver(r) => {
                    if r.mutability.is_some() {
                        params.push("&mut self".to_string());
                    } else if r.reference.is_some() {
                        params.push("&self".to_string());
                    } else {
                        params.push("self".to_string());
                    }
                }
                FnArg::Typed(PatType { pat, .. }) => {
                    if let Pat::Ident(pi) = pat.as_ref() {
                        params.push(pi.ident.to_string());
                    }
                }
            }
        }
        params
    }

    fn type_to_string(ty: &Type) -> String {
        let s = quote::quote!(#ty).to_string();
        s.replace(' ', "")
    }

    fn extract_target_functions_from_block(block: &syn::Block) -> Vec<String> {
        let builtins = Self::rust_builtins();
        let mut called = Vec::new();

        struct CallVisitor<'a> {
            builtins: &'a HashSet<&'static str>,
            called: &'a mut Vec<String>,
        }

        impl<'ast, 'a> Visit<'ast> for CallVisitor<'a> {
            fn visit_expr_call(&mut self, i: &'ast ExprCall) {
                if let Expr::Path(ref ep) = *i.func {
                    if let Some(seg) = ep.path.segments.last() {
                        let name = seg.ident.to_string();
                        if !self.builtins.contains(name.as_str()) && !self.called.contains(&name) {
                            self.called.push(name);
                        }
                    }
                }
                syn::visit::visit_expr_call(self, i);
            }

            fn visit_expr_method_call(&mut self, i: &'ast ExprMethodCall) {
                let name = i.method.to_string();
                if !self.builtins.contains(name.as_str()) && !self.called.contains(&name) {
                    self.called.push(name);
                }
                syn::visit::visit_expr_method_call(self, i);
            }
        }

        let mut visitor = CallVisitor {
            builtins: &builtins,
            called: &mut called,
        };
        visitor.visit_block(block);
        called
    }
}
