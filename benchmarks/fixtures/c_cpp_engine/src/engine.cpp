#include <vector>

namespace engine {
class Scheduler {
public:
    void tick() {}
};

struct EngineConfig {
    int threads;
};

int run_scheduler(int threads) {
    return threads;
}
}
