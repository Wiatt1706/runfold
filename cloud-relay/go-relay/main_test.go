package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

func TestResolveOnlineDevices(t *testing.T) {
	for _, key := range []string{"RUNFOLD_LICENSE_FILE", "RUNFOLD_DEVICES_FILE", "RUNFOLD_USAGE_FILE"} {
		t.Setenv(key, "")
	}
	hub := newHub()
	server := httptest.NewServer(hub)
	defer server.Close()
	register := func(id, query string) *websocket.Conn {
		t.Helper()
		header := http.Header{}
		header.Set("X-Runfold-Relay-Key", relaySecret)
		header.Set("X-Runfold-Device-Token", strings.Repeat("a", 48))
		ws, _, err := websocket.DefaultDialer.Dial("ws"+strings.TrimPrefix(server.URL, "http")+"/ws/device/"+id+"?"+query, header)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { ws.Close() })
		ws.SetReadDeadline(time.Now().Add(3 * time.Second))
		var reply map[string]any
		if err := ws.ReadJSON(&reply); err != nil || reply["type"] != "registered" {
			t.Fatalf("registration of %s failed: %v", id, err)
		}
		return ws
	}
	resolve := func(target string, status int) map[string]any {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, "/api/resolve/"+target, nil)
		res := httptest.NewRecorder()
		hub.ServeHTTP(res, req)
		var data map[string]any
		if res.Code != status || json.Unmarshal(res.Body.Bytes(), &data) != nil {
			t.Fatalf("resolve %s: got %d %s, want %d", target, res.Code, res.Body, status)
		}
		return data
	}
	register("pc_office", "kind=desktop&code=482917305&logo=cpu")
	register("mob_test", "kind=mobile&code=771234568&name=Phone&logo=bolt&color=%23059669")
	for _, target := range []string{"771234568", "771%20234%20568", "771-234-568", "mob_test"} {
		phone := resolve(target, 200)
		wantCode := "771234568"
		if target == "mob_test" {
			wantCode = ""
		}
		if phone["device_id"] != "mob_test" || phone["device_kind"] != "mobile" || phone["device_name"] != "Phone" ||
			phone["base_path"] != "/d/mob_test" || phone["connect_code"] != wantCode || phone["online"] != true ||
			phone["logo"] != "bolt" || phone["color"] != "#059669" || len(phone) != 8 {
			t.Fatalf("unexpected phone: %v", phone)
		}
	}
	register("mob_test", "code=771234568")
	if resolve("771234568", 200)["device_kind"] != "mobile" {
		t.Fatal("replacement connection lost its phone identity")
	}
	phone := register("mob_test", "code=482917305")
	resolve("771234568", 404)
	resolve("482917305", 409)
	resolve("mob_test", 200)
	phone.Close()
	deadline := time.Now().Add(3 * time.Second)
	for {
		hub.mu.RLock()
		offline := hub.devices["mob_test"] == nil
		hub.mu.RUnlock()
		if offline || time.Now().After(deadline) {
			break
		}
		time.Sleep(time.Millisecond)
	}
	resolve("mob_test", 404)
	if pc := resolve("482917305", 200); pc["device_id"] != "pc_office" || pc["device_kind"] != "desktop" {
		t.Fatalf("expected surviving desktop, got %v", pc)
	}
	register("mob_invalid", "code=12a3456789")
	resolve("123456789", 404)
}

func TestMobileStreamRouting(t *testing.T) {
	// No registered PC. HTTP must still answer the preflight and expose
	// offline errors to the browser; only WebSocket upgrades take the WS path.
	hub := &Hub{}
	for _, tt := range []struct {
		method  string
		suffix  string
		origin  string
		upgrade bool
		status  int
		cors    string
	}{
		{http.MethodOptions, "", "https://localhost", false, http.StatusNoContent, "https://localhost"},
		{http.MethodPost, "", "https://localhost", false, http.StatusServiceUnavailable, "https://localhost"},
		{http.MethodPost, "/start", "https://mobile.example", false, http.StatusServiceUnavailable, ""},
		{http.MethodGet, "", "", true, http.StatusServiceUnavailable, ""},
	} {
		req := httptest.NewRequest(tt.method, "/d/pc_test/api/remote/stream"+tt.suffix, nil)
		if tt.origin != "" {
			req.Header.Set("Origin", tt.origin)
		}
		if tt.upgrade {
			req.Header.Set("Connection", "Upgrade")
			req.Header.Set("Upgrade", "websocket")
		}
		res := httptest.NewRecorder()
		hub.ServeHTTP(res, req)
		if res.Code != tt.status || res.Header().Get("Access-Control-Allow-Origin") != tt.cors {
			t.Errorf("%s %s: status %d, headers %v", tt.method, req.URL.Path, res.Code, res.Header())
		}
	}
}
