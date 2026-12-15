package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"time"
)

// OS is a minimal OpenSearch client: JSON in, JSON out.
type OS struct {
	url    string
	client *http.Client
}

func NewOS(url string) *OS {
	tr := http.DefaultTransport.(*http.Transport).Clone()
	tr.MaxIdleConnsPerHost = 64
	return &OS{url: url, client: &http.Client{Transport: tr, Timeout: 10 * time.Minute}}
}

func (o *OS) Do(method, path, contentType string, body []byte, out any) error {
	req, err := http.NewRequest(method, o.url+path, bytes.NewReader(body))
	if err != nil {
		return err
	}
	if body != nil {
		req.Header.Set("Content-Type", contentType)
	}
	resp, err := o.client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	b, err := io.ReadAll(resp.Body)
	if err != nil {
		return err
	}
	if resp.StatusCode >= 300 {
		return fmt.Errorf("%s %s: %d %.500s", method, path, resp.StatusCode, b)
	}
	if out != nil {
		return json.Unmarshal(b, out)
	}
	return nil
}

func (o *OS) JSON(method, path string, body any, out any) error {
	var b []byte
	if body != nil {
		var err error
		if b, err = json.Marshal(body); err != nil {
			return err
		}
	}
	return o.Do(method, path, "application/json", b, out)
}

// Bulk sends an NDJSON body and fails if any item failed.
func (o *OS) Bulk(path string, ndjson []byte) error {
	var r struct {
		Errors bool `json:"errors"`
		Items  []map[string]struct {
			Status int             `json:"status"`
			Error  json.RawMessage `json:"error"`
		} `json:"items"`
	}
	if err := o.Do("POST", path, "application/x-ndjson", ndjson, &r); err != nil {
		return err
	}
	if r.Errors {
		for _, it := range r.Items {
			for _, x := range it {
				if x.Error != nil {
					return fmt.Errorf("bulk: %d %s", x.Status, x.Error)
				}
			}
		}
	}
	return nil
}

// WaitUp polls the cluster until it answers green or yellow.
func (o *OS) WaitUp(timeout time.Duration) (string, error) {
	deadline := time.Now().Add(timeout)
	for {
		var info struct {
			Version struct{ Number string } `json:"version"`
		}
		if err := o.JSON("GET", "/", nil, &info); err == nil {
			if err := o.JSON("GET", "/_cluster/health?wait_for_status=yellow&timeout=30s", nil, nil); err == nil {
				return info.Version.Number, nil
			}
		}
		if time.Now().After(deadline) {
			return "", fmt.Errorf("OpenSearch not up after %s", timeout)
		}
		time.Sleep(500 * time.Millisecond)
	}
}
