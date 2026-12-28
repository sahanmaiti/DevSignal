// Core/Networking/APIError.swift
//
// PURPOSE:
//   Defines all the ways a network call can fail.
//   Using an enum instead of generic Error means every failure
//   has a specific cause — easier to handle and display to the user.
//
// ERROR ENUM PATTERN:
//   In Python you raise specific exception types.
//   In Swift you define a typed enum that conforms to Error,
//   then throw it. Callers catch specific cases.

import Foundation

enum APIError: Error, LocalizedError {
    case invalidURL
    case unauthorized           // 401 — missing or rejected credential
    case forbidden              // 403 — credential is not a client key
    case notFound               // 404 — job doesn't exist
    case serverError(Int)       // 500+ — server crashed
    case decodingFailed(String) // JSON didn't match our struct
    case networkUnavailable     // offline, or the server did not answer
    case rateLimited
    case cancelled              // request cancelled (e.g. SwiftUI task cancellation)
    case unknown(String)        // catch-all
    
    // errorDescription is shown to the user.
    // LocalizedError protocol requires this property.
    var errorDescription: String? {
        switch self {
        case .invalidURL:
            return "Invalid server URL. Check your settings."
        case .unauthorized:
            return "This key was rejected. Open Settings and disconnect, then sign in with a client key."
        case .forbidden:
            return "This key cannot be used on the phone. Use a client key."
        case .notFound:
            return "Job not found."
        case .serverError(let code):
            return "Server error (\(code)). Try again later."
        case .decodingFailed:
            return "This app couldn't read the server's reply. Try again later."
        case .networkUnavailable:
            return "Couldn't reach the server. Check your connection and try again."
        case .rateLimited:
            return "Too many requests. Wait a minute and try again."
        case .unknown(let msg):
            return msg
        case .cancelled:
            return nil
        }
    }
}
