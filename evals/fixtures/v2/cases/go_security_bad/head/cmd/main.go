package main

import (
    "crypto/md5"
    "crypto/tls"
    "net/http"
)

func insecureClient() *http.Client {
    return &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{InsecureSkipVerify: true}}}
}

func fetch(url string) (*http.Response, error) {
    return http.Get(url)
}

func weakDigest(value []byte) [16]byte {
    return md5.Sum(value)
}
