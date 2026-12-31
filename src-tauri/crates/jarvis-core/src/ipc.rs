use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RpcRequest {
    pub jsonrpc: String,
    pub id: u64,
    pub method: String,
    #[serde(default)]
    pub params: Value,
}

impl RpcRequest {
    pub fn new(id: u64, method: impl Into<String>, params: Value) -> Self {
        Self {
            jsonrpc: "2.0".to_string(),
            id,
            method: method.into(),
            params,
        }
    }

    pub fn to_ndjson_line(&self) -> Result<String, serde_json::Error> {
        let mut s = serde_json::to_string(self)?;
        s.push('\n');
        Ok(s)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RpcError {
    pub code: i64,
    pub message: String,
    #[serde(default)]
    pub data: Option<Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RpcResponse {
    pub jsonrpc: String,
    pub id: Option<u64>,
    #[serde(default)]
    pub result: Option<Value>,
    #[serde(default)]
    pub error: Option<RpcError>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RpcNotification {
    pub jsonrpc: String,
    pub method: String,
    #[serde(default)]
    pub params: Value,
}

#[derive(Debug, Clone, PartialEq)]
pub enum InboundRpcMessage {
    Response(RpcResponse),
    Notification(RpcNotification),
}

pub fn parse_inbound_line(line: &str) -> Result<InboundRpcMessage, serde_json::Error> {
    let val: Value = serde_json::from_str(line)?;
    if val.get("id").is_some() && (val.get("result").is_some() || val.get("error").is_some()) {
        Ok(InboundRpcMessage::Response(serde_json::from_value(val)?))
    } else {
        Ok(InboundRpcMessage::Notification(serde_json::from_value(
            val,
        )?))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn roundtrips_requests_responses_and_notifications() {
        let req = RpcRequest::new(42, "ping", json!({}));
        let line = req.to_ndjson_line().unwrap();
        assert!(line.ends_with('\n'));
        let decoded: RpcRequest = serde_json::from_str(line.trim()).unwrap();
        assert_eq!(decoded, req);

        let resp_msg =
            parse_inbound_line(r#"{"jsonrpc":"2.0","id":42,"result":{"status":"ok"}}"#).unwrap();
        assert!(matches!(resp_msg, InboundRpcMessage::Response(_)));

        let notif_msg = parse_inbound_line(
            r#"{"jsonrpc":"2.0","method":"clap.detected","params":{"confidence":0.9}}"#,
        )
        .unwrap();
        assert!(matches!(notif_msg, InboundRpcMessage::Notification(_)));
    }
}
