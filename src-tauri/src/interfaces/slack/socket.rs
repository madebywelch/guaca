use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use tokio::time::timeout;
use tokio_tungstenite::tungstenite::{protocol::WebSocketConfig, Message};

const HELLO_DEADLINE: Duration = Duration::from_secs(15);
const IDLE_DEADLINE: Duration = Duration::from_secs(90);
const FRAME_LIMIT: usize = 1024 * 1024;

pub(super) async fn receive(
    url: &str,
    mut connected: impl FnMut(),
    mut take: impl FnMut(&Value) -> bool,
) {
    let config = WebSocketConfig::default()
        .max_message_size(Some(FRAME_LIMIT))
        .max_frame_size(Some(FRAME_LIMIT));
    let open = tokio_tungstenite::connect_async_with_config(url, Some(config), false);
    let Ok(Ok((mut wire, _))) = timeout(HELLO_DEADLINE, open).await else { return };
    let mut greeted = false;
    loop {
        let window = if greeted { IDLE_DEADLINE } else { HELLO_DEADLINE };
        let Ok(Some(Ok(frame))) = timeout(window, wire.next()).await else { break };
        match frame {
            Message::Text(text) => {
                let Ok(frame) = serde_json::from_str::<Value>(&text) else { continue };
                match frame["type"].as_str() {
                    Some("hello") => {
                        if !greeted {
                            greeted = true;
                            connected();
                        }
                    }
                    Some("disconnect") => break,
                    _ if greeted => {
                        if let Some(id) = frame["envelope_id"].as_str() {
                            if !take(&frame) {
                                break;
                            }
                            if wire
                                .send(Message::text(json!({ "envelope_id": id }).to_string()))
                                .await
                                .is_err()
                            {
                                break;
                            }
                        }
                    }
                    _ => {}
                }
            }
            Message::Ping(_) => {
                if wire.flush().await.is_err() {
                    break;
                }
            }
            Message::Close(_) => break,
            _ => {}
        }
    }
}
