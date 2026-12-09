import { objPlan } from './plan-files.js';

self.onmessage = ({ data }) => {
  try {
    self.postMessage({ plan: objPlan(data) });
  } catch (error) {
    self.postMessage({ error: error.message });
  }
};
