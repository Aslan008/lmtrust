// models.rs — DTO models for lmtrust-rust JSON communication.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct FunctionInfoDto {
    pub name: String,
    pub params: Vec<String>,
    pub is_method: bool,
    pub class_name: String,
    pub lineno: usize,
    pub is_async: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MarkerDto {
    pub layer: String,
    pub direction: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ValidationResultDto {
    pub valid: bool,
    pub errors: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CountResultDto {
    pub count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CoverageItemDto {
    pub name: String,
    pub class_name: String,
    pub layer: String,
    pub direction: String,
    pub source: String,
    pub lineno: usize,
    pub target_functions: Vec<String>,
}
