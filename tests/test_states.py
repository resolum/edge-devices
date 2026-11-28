from alivia_edge.alerts.infrastructure.states import MicView, build_payload


def test_reports_connection_audio_faults_and_battery():
    heard: dict[int, str] = {}
    payload = build_payload([(1, MicView(True, "SOLO_CEROS", 70)), (6, None)], heard, pending_events=2, uptime_s=5)
    mic, absent = payload["devices"]
    assert payload["edge"] == {"pendingEvents": 2, "uptimeS": 5}
    assert mic["connectionStatus"] == "CONNECTED" and mic["operationalStatus"] == "DEGRADED"
    assert mic["faults"] == ["SOLO_CEROS"] and mic["batteryPct"] == 70 and "lastCommunicationAt" in mic
    assert absent["connectionStatus"] == "DISCONNECTED" and "lastCommunicationAt" not in absent


def test_a_microphone_that_left_keeps_when_it_was_last_heard():
    heard: dict[int, str] = {}
    build_payload([(1, MicView(True, "OK"))], heard, 0, 0)
    [mic] = build_payload([(1, MicView(False))], heard, 0, 0)["devices"]
    assert mic["connectionStatus"] == "DISCONNECTED" and mic["lastCommunicationAt"] == heard[1]
