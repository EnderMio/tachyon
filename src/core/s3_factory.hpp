#pragma once

#include <aws/core/auth/AWSCredentialsProvider.h>
#include <aws/core/http/HttpTypes.h>
#include <aws/s3/S3Client.h>

#include "core/config.hpp"

class S3Factory {
public:
    // Local path-style S3 contract for Tachyon:
    // - Path-style addressing (disable virtual-host style)
    // - Plain HTTP when requested by config
    // - Region stays fixed; endpoint follows config with a local default
    static constexpr const char* kLocalEndpoint = "127.0.0.1:4566";
    static constexpr const char* kLocalRegion = "us-east-1";

    static Aws::S3::S3Client CreateClient() {
        return CreateClient(TachyonConfig::Get(), 64);
    }

    static Aws::S3::S3Client CreateClient(const TachyonConfig& config, unsigned max_connections) {
        Aws::S3::S3ClientConfiguration client_config;
        client_config.endpointOverride = config.s3_endpoint.empty() ? kLocalEndpoint : config.s3_endpoint.c_str();
        client_config.region = config.s3_region.empty() ? kLocalRegion : config.s3_region.c_str();
        if (config.s3_force_http_scheme || client_config.endpointOverride == kLocalEndpoint) {
            client_config.scheme = Aws::Http::Scheme::HTTP;
        }
        client_config.useVirtualAddressing = false;  // force path-style
        client_config.maxConnections = max_connections;

        return Aws::S3::S3Client(
            Aws::Auth::AWSCredentials(
                config.s3_access_key.c_str(),
                config.s3_secret_key.c_str()
            ),
            nullptr,
            client_config
        );
    }
};
